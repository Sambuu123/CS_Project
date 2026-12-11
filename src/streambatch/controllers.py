"""Batch-size controllers used by the stream-processing simulator."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class AdaptiveConfig:
    """Current batch and maximum buffering-time settings.

    ``trigger`` events are enough to start a batch, which still takes up to
    ``batch_size`` of them; by default a batch starts when it is full.
    """

    batch_size: int
    max_wait_ms: float
    trigger: int | None = None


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
    # Measurements since the previous update, used by model-based controllers.
    arrivals: int = 0
    interval_ms: float = 0.0
    service_samples: tuple[tuple[int, float], ...] = ()
    # (batch size, CPU ms) per batch: the part of the service time spent on CPU.
    # In the simulator all service time is CPU; on a real disk it excludes I/O wait.
    cpu_samples: tuple[tuple[int, float], ...] = ()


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


class OnlineCostModel:
    """Online estimates of the arrival rate and the batch cost h + c*b.

    The rate is an exponentially weighted average of arrivals per interval.
    h and c come from exponentially weighted least squares on observed
    (batch size, service time) pairs, so they follow slow drifts such as CPU
    contention. Until two different batch sizes have been seen the priors are
    kept, because one size cannot separate h from c.
    """

    def __init__(self, prior_h_ms: float, prior_c_ms: float, rate_weight: float = 0.3,
                 cost_decay: float = 0.98) -> None:
        self.h_ms = prior_h_ms
        self.c_ms = prior_c_ms
        self.rate_per_ms: float | None = None
        self.rate_weight = rate_weight
        self.cost_decay = cost_decay
        self._sums = [0.0] * 5  # weight, sum b, sum b^2, sum s, sum b*s

    def observe(self, snapshot: ControlSnapshot, samples: tuple[tuple[int, float], ...] | None = None) -> None:
        """Update from one snapshot; ``samples`` replaces its service samples."""
        if samples is None:
            samples = snapshot.service_samples
        if snapshot.interval_ms > 0:
            rate = snapshot.arrivals / snapshot.interval_ms
            if self.rate_per_ms is None:
                self.rate_per_ms = rate
            else:
                self.rate_per_ms += self.rate_weight * (rate - self.rate_per_ms)
        sums = self._sums
        for size, service_ms in samples:
            for i in range(5):
                sums[i] *= self.cost_decay
            sums[0] += 1.0
            sums[1] += size
            sums[2] += size * size
            sums[3] += service_ms
            sums[4] += size * service_ms
        weight, sb, sbb, ss, sbs = sums
        determinant = weight * sbb - sb * sb
        if weight > 0 and determinant > 1e-9 * max(1.0, weight * sbb):
            c = (weight * sbs - sb * ss) / determinant
            h = (ss - c * sb) / weight
            if c > 0 and h > 0:
                self.c_ms, self.h_ms = c, h


def optimal_wait_ms(rate_per_ms: float, h_ms: float, c_ms: float, cpu_weight: float) -> float:
    """Wait that minimizes mean latency + cpu_weight * CPU time per event.

    With x = 1 + lambda*W the light-load model gives
    J(x) = (x - 1/x) / (2 lambda) + c*x + (cpu_weight*h - c) / x + const,
    which is convex when it has an interior minimum at
    x* = sqrt((2 lambda (cpu_weight*h - c) - 1) / (1 + 2 lambda c)).
    Returns 0 when no positive wait pays off.
    """
    if rate_per_ms <= 0:
        return 0.0
    ratio = (2 * rate_per_ms * (cpu_weight * h_ms - c_ms) - 1) / (1 + 2 * rate_per_ms * c_ms)
    if ratio <= 1:
        return 0.0
    return (math.sqrt(ratio) - 1) / rate_per_ms


def optimal_count(rate_per_ms: float, h_ms: float, c_ms: float, cpu_weight: float) -> int:
    """Queue length at which starting a batch minimizes mean latency + cpu_weight * CPU time per event.

    With a batch of K started when the K-th event arrives, light load gives
    J(K) = (K - 1) / (2 lambda) + h + c*K + cpu_weight * (c + h/K), minimal at
    K* = sqrt(2 lambda cpu_weight h / (1 + 2 lambda c)).
    """
    if rate_per_ms <= 0 or h_ms <= 0:
        return 1
    return max(1, round(math.sqrt(2 * rate_per_ms * cpu_weight * h_ms / (1 + 2 * rate_per_ms * c_ms))))


@dataclass
class OptimalWaitController:
    """RA-Opt: the wait is set to the cost-optimal W* of the estimated model.

    Batch size follows the backlog exactly as in ``CpuBudgetController``.
    ``cpu_weight`` (alpha) is how many milliseconds of mean latency one
    millisecond of CPU time per event is worth.

    With ``charge="cpu"`` only the CPU part of the batch overhead is charged:
    a second model fits h_cpu + c_cpu*b to the per-batch CPU samples. As
    E = c_cpu + h_cpu / x, the optimum keeps its closed form with h replaced
    by h_cpu, while c still comes from the full service time (latency).
    """

    config: AdaptiveConfig
    memory_budget_bytes: int
    cpu_weight: float = 20.0
    prior_h_ms: float = 2.0
    prior_c_ms: float = 0.48
    min_batch_size: int = 8
    max_batch_size: int = 128
    min_wait_ms: float = 2.0
    max_wait_ms: float = 100.0
    memory_pressure_ratio: float = 0.75
    batch_growth: float = 2.0
    charge: str = "service"

    def __post_init__(self) -> None:
        if self.charge not in ("service", "cpu"):
            raise ValueError(f"unknown charge: {self.charge}")
        self.model = OnlineCostModel(self.prior_h_ms, self.prior_c_ms)
        self.cpu_model = OnlineCostModel(self.prior_h_ms, self.prior_c_ms)

    @property
    def charged_h_ms(self) -> float:
        return self.cpu_model.h_ms if self.charge == "cpu" else self.model.h_ms

    def update(self, snapshot: ControlSnapshot) -> AdaptiveConfig:
        self.model.observe(snapshot)
        if self.charge == "cpu":
            self.cpu_model.observe(snapshot, snapshot.cpu_samples)
        batch = self.config.batch_size
        wait = self.config.max_wait_ms
        memory_ratio = snapshot.memory_bytes / max(1, self.memory_budget_bytes)
        if snapshot.queue_length >= batch or memory_ratio >= self.memory_pressure_ratio:
            batch = min(self.max_batch_size, math.ceil(batch * self.batch_growth))
        if self.model.rate_per_ms is not None:
            wait = optimal_wait_ms(
                self.model.rate_per_ms, self.charged_h_ms, self.model.c_ms, self.cpu_weight
            )
        wait = min(self.max_wait_ms, max(self.min_wait_ms, wait))
        self.config = AdaptiveConfig(batch, wait)
        return self.config


@dataclass
class CountThresholdController(OptimalWaitController):
    """RA-K: start a batch when the cost-optimal number of events is waiting.

    Same online estimates as RA-Opt; only the rule for starting differs. The
    wait limit of the initial config stays as a safety timer, so that a sudden
    drop of the rate cannot strand a few events.
    """

    def update(self, snapshot: ControlSnapshot) -> AdaptiveConfig:
        wait = self.config.max_wait_ms
        batch = super().update(snapshot).batch_size
        trigger = self.config.trigger
        if self.model.rate_per_ms is not None:
            trigger = min(batch, optimal_count(
                self.model.rate_per_ms, self.charged_h_ms, self.model.c_ms, self.cpu_weight))
        self.config = AdaptiveConfig(batch, wait, trigger)
        return self.config


@dataclass
class ClipperAimdController:
    """Clipper-style AIMD on the batch size (Crankshaw et al., NSDI 2017).

    While every batch finished within ``batch_slo_ms`` the batch size grows by
    ``increase`` events; once a batch takes longer it is cut by ``backoff``.
    The wait threshold stays fixed. Clipper bounds the *processing* time of a
    batch, not the end-to-end latency, so queueing does not shrink the batch.
    """

    config: AdaptiveConfig
    batch_slo_ms: float = 62.5
    increase: int = 4
    backoff: float = 0.9
    min_batch_size: int = 8
    max_batch_size: int = 128

    def update(self, snapshot: ControlSnapshot) -> AdaptiveConfig:
        batch = self.config.batch_size
        samples = snapshot.service_samples
        if samples:
            if max(service for _, service in samples) > self.batch_slo_ms:
                batch = max(self.min_batch_size, math.floor(batch * self.backoff))
            elif snapshot.queue_length >= batch:
                batch = min(self.max_batch_size, batch + self.increase)
        self.config = AdaptiveConfig(batch, self.config.max_wait_ms)
        return self.config


@dataclass
class FixedPointIntervalController:
    """Batch interval by fixed-point iteration (Das et al., SoCC 2014).

    Spark Streaming is stable while a batch is processed faster than the next
    one is collected. Das et al. iterate the interval towards the smallest
    value whose processing time is a fraction ``rho`` of the interval. Here
    the interval is the wait threshold: W_{k+1} = mean service time / rho,
    which converges to W = (h + c) / (rho - c*lambda) under the linear cost
    model (a timeout batch holds 1 + lambda*W events on average).
    The batch size is left at its maximum, as interval batching has no cap.
    """

    config: AdaptiveConfig
    rho: float = 0.8
    min_wait_ms: float = 2.0
    max_wait_ms: float = 100.0

    def update(self, snapshot: ControlSnapshot) -> AdaptiveConfig:
        wait = self.config.max_wait_ms
        if snapshot.service_samples:
            mean_service = sum(s for _, s in snapshot.service_samples) / len(snapshot.service_samples)
            wait = min(self.max_wait_ms, max(self.min_wait_ms, mean_service / self.rho))
        self.config = AdaptiveConfig(self.config.batch_size, wait)
        return self.config
