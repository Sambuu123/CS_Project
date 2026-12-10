"""Batch-size controllers used by the stream-processing simulator."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class AdaptiveConfig:
    """Current batch and maximum buffering-time settings."""

    batch_size: int
    max_wait_ms: float


@dataclass(frozen=True)
class ControlSnapshot:
    """Metrics observed at a controller update."""

    now_ms: float
    queue_length: int
    queue_growth: int
    oldest_wait_ms: float
    recent_p95_latency_ms: float
    cpu_utilization: float
    memory_bytes: int
    memory_budget_bytes: int


class Controller(Protocol):
    config: AdaptiveConfig

    def update(self, snapshot: ControlSnapshot) -> AdaptiveConfig:
        """Return the next configuration."""


@dataclass
class FixedController:
    """Baseline with an unchanged batch size and timeout."""

    config: AdaptiveConfig

    def update(self, snapshot: ControlSnapshot) -> AdaptiveConfig:
        return self.config


@dataclass
class LatencyOnlyController:
    """Baseline that adapts using observed latency only."""

    config: AdaptiveConfig
    latency_target_ms: float
    min_batch_size: int = 8
    max_batch_size: int = 128
    min_wait_ms: float = 2.0
    max_wait_ms: float = 100.0
    batch_step: int = 8
    wait_step_ms: float = 2.0

    def update(self, snapshot: ControlSnapshot) -> AdaptiveConfig:
        batch = self.config.batch_size
        wait = self.config.max_wait_ms
        latency = snapshot.recent_p95_latency_ms

        if latency > self.latency_target_ms:
            batch = max(self.min_batch_size, batch - self.batch_step)
            wait = max(self.min_wait_ms, wait - self.wait_step_ms)
        elif (
            latency < self.latency_target_ms * 0.70
            and snapshot.queue_length >= batch
        ):
            batch = min(self.max_batch_size, batch + self.batch_step)

        self.config = AdaptiveConfig(batch, wait)
        return self.config


@dataclass
class ResourceAwareController:
    """Feedback controller using queue, latency, CPU, and memory signals."""

    config: AdaptiveConfig
    latency_target_ms: float
    memory_budget_bytes: int
    min_batch_size: int = 8
    max_batch_size: int = 128
    min_wait_ms: float = 2.0
    max_wait_ms: float = 100.0
    batch_step: int = 8
    wait_step_ms: float = 2.0
    cpu_headroom_limit: float = 0.85
    memory_pressure_ratio: float = 0.75

    def update(self, snapshot: ControlSnapshot) -> AdaptiveConfig:
        batch = self.config.batch_size
        wait = self.config.max_wait_ms
        memory_ratio = snapshot.memory_bytes / max(1, self.memory_budget_bytes)

        # Reduce retained data first when memory pressure is high.
        if memory_ratio >= self.memory_pressure_ratio:
            batch = max(self.min_batch_size, batch - self.batch_step)
            wait = max(self.min_wait_ms, wait - self.wait_step_ms)
        # Waiting latency is controllable by flushing a partially filled batch.
        elif snapshot.oldest_wait_ms >= self.latency_target_ms * 0.70:
            wait = max(self.min_wait_ms, wait - self.wait_step_ms)
        # Larger batches can amortize per-batch overhead if resources permit.
        elif (
            snapshot.queue_growth > 0
            and (
                snapshot.cpu_utilization < self.cpu_headroom_limit
                or snapshot.queue_length >= 2 * batch
            )
        ):
            batch = min(self.max_batch_size, batch + self.batch_step)
        # Under CPU saturation, changing the batch cannot create capacity.

        self.config = AdaptiveConfig(batch, wait)
        return self.config


@dataclass
class CpuBudgetController:
    """Resource-aware controller that spends spare CPU to reduce waiting.

    Batch size follows the backlog: with service time h + c*b the capacity
    b / (h + c*b) increases in b, so a backlog is drained fastest by growing
    the batch, also when the backlog is what fills the memory budget.
    The wait threshold follows CPU utilization: below the band partial batches
    are sent earlier, above it events wait longer so fewer batches are paid for.
    The overhead saved by waiting shrinks like 1 / (1 + rate * wait), so the
    wait never exceeds ``wait_ceiling_ms``.
    """

    config: AdaptiveConfig
    memory_budget_bytes: int
    min_batch_size: int = 8
    max_batch_size: int = 128
    min_wait_ms: float = 2.0
    wait_ceiling_ms: float = 20.0
    cpu_target: float = 0.70
    cpu_band: float = 0.05
    memory_pressure_ratio: float = 0.75
    batch_growth: float = 2.0
    wait_factor: float = 1.25

    def update(self, snapshot: ControlSnapshot) -> AdaptiveConfig:
        batch = self.config.batch_size
        wait = self.config.max_wait_ms
        memory_ratio = snapshot.memory_bytes / max(1, self.memory_budget_bytes)

        if snapshot.queue_length >= batch or memory_ratio >= self.memory_pressure_ratio:
            batch = min(self.max_batch_size, math.ceil(batch * self.batch_growth))

        if snapshot.cpu_utilization > self.cpu_target + self.cpu_band:
            wait *= self.wait_factor
        elif snapshot.cpu_utilization < self.cpu_target - self.cpu_band:
            wait /= self.wait_factor
        wait = min(self.wait_ceiling_ms, max(self.min_wait_ms, wait))

        self.config = AdaptiveConfig(batch, wait)
        return self.config
