"""Deterministic discrete-event model for adaptive micro-batching."""

from __future__ import annotations

import math
import random
from collections import deque
from dataclasses import dataclass
from typing import Callable

from .admission import Admission, AdmitAll
from .controllers import (
    AdaptiveConfig,
    ControlSnapshot,
    Controller,
    FixedController,
)
from .workloads import Workload


@dataclass(frozen=True)
class SimulationConfig:
    monitor_interval_ms: float = 100.0
    latency_target_ms: float = 250.0
    memory_budget_bytes: int = 1_000_000
    bytes_per_event: int = 512
    batch_overhead_ms: float = 2.0
    per_event_service_ms: float = 0.48
    initial_batch_size: int = 32
    initial_max_wait_ms: float = 20.0
    min_batch_size: int = 8
    max_batch_size: int = 128
    min_wait_ms: float = 2.0
    max_wait_ms: float = 100.0
    latency_sample_size: int = 256
    # (start_ms, end_ms, factor): batches dispatched inside the window take
    # ``factor`` times longer, modelling CPU contention from another process.
    slowdowns: tuple[tuple[float, float, float], ...] = ()
    # Optional departures from the h + c*b model (seeded): lognormal noise with
    # mean 1 on every batch, and rare fixed-length stalls.
    service_noise_sigma: float = 0.0
    stall_probability: float = 0.0
    stall_ms: float = 150.0


@dataclass(frozen=True)
class SimulationResult:
    workload: str
    policy: str
    seed: int
    generated_events: int
    completed_events: int
    batches: int
    simulated_elapsed_ms: float
    throughput_per_s: float
    streaming_throughput_per_s: float
    completed_by_stream_end: int
    mean_latency_ms: float
    p95_latency_ms: float
    max_latency_ms: float
    deadline_violation_rate: float
    modeled_cpu_utilization: float
    peak_modeled_memory_bytes: int
    peak_queue_length: int
    mean_batch_size: float
    final_batch_size: int
    final_max_wait_ms: float


@dataclass(frozen=True)
class _Event:
    event_id: int
    arrival_ms: float


class FIFOEventQueue(deque[_Event]):
    """Explicit FIFO buffer; deque append/popleft preserve arrival order."""


class BatchGenerator:
    """Select and remove the next FIFO batch under size/timeout rules."""

    @staticmethod
    def ready(queue: FIFOEventQueue, now_ms: float, config: AdaptiveConfig) -> bool:
        return bool(queue) and (
            len(queue) >= (config.trigger or config.batch_size)
            or now_ms + 1e-9 >= queue[0].arrival_ms + config.max_wait_ms
        )

    @staticmethod
    def take(queue: FIFOEventQueue, batch_size: int) -> list[_Event]:
        return [queue.popleft() for _ in range(min(batch_size, len(queue)))]


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return ordered[index]


def _make_snapshot(
    *,
    now_ms: float,
    queue: deque[_Event],
    queue_growth: int,
    latencies: list[float],
    cpu_utilization: float,
    memory_bytes: int,
    config: SimulationConfig,
    arrivals: int = 0,
    interval_ms: float = 0.0,
    service_samples: tuple[tuple[int, float], ...] = (),
) -> ControlSnapshot:
    recent = latencies[-config.latency_sample_size :]
    oldest_wait = max(0.0, now_ms - queue[0].arrival_ms) if queue else 0.0
    return ControlSnapshot(
        now_ms=now_ms,
        queue_length=len(queue),
        queue_growth=queue_growth,
        oldest_wait_ms=oldest_wait,
        recent_p95_latency_ms=_percentile(recent, 0.95),
        cpu_utilization=min(1.0, max(0.0, cpu_utilization)),
        memory_bytes=memory_bytes,
        memory_budget_bytes=config.memory_budget_bytes,
        arrivals=arrivals,
        interval_ms=interval_ms,
        service_samples=service_samples,
        cpu_samples=service_samples,  # all simulated service time is CPU
    )


def run_simulation(
    workload: Workload,
    seed: int,
    controller_factory: Callable[[SimulationConfig], Controller],
    config: SimulationConfig | None = None,
    policy_name: str = "custom",
    controller_trace: list[dict[str, object]] | None = None,
    admission: Admission | None = None,
) -> SimulationResult:
    """Run a FIFO simulation; optionally append controller observations.

    With ``admission`` some events may be turned away: they are the difference
    between ``generated_events`` and ``completed_events``.
    """
    cfg = config or SimulationConfig()
    arrivals = workload.arrivals_ms(seed)
    controller = controller_factory(cfg)
    gate = admission or AdmitAll()
    noise = random.Random(seed * 7919 + 1)
    queue = FIFOEventQueue()
    latencies: list[float] = []
    completion_times: list[float] = []
    busy_intervals: list[tuple[float, float]] = []
    event_cursor = 0
    now_ms = 0.0
    next_monitor_ms = cfg.monitor_interval_ms
    last_queue_length = 0
    in_flight: list[_Event] | None = None
    completion_ms: float | None = None
    batch_count = 0
    batch_sizes: list[int] = []
    completed = 0
    peak_memory = 0
    peak_queue = 0
    last_dispatched_batch_size = 0
    arrivals_since_update = 0
    service_since_update: list[tuple[int, float]] = []
    last_update_ms = 0.0
    in_flight_service_ms = 0.0

    def resident_memory() -> int:
        resident_count = len(queue) + (len(in_flight) if in_flight else 0)
        return resident_count * cfg.bytes_per_event

    def dispatch_if_ready() -> bool:
        nonlocal in_flight, completion_ms, batch_count, peak_memory
        nonlocal last_dispatched_batch_size, in_flight_service_ms
        if in_flight is not None or not queue:
            return False
        active = controller.config
        if not BatchGenerator.ready(queue, now_ms, active):
            return False
        while queue and gate.expired(now_ms - queue[0].arrival_ms, min(len(queue), active.batch_size)):
            queue.popleft()
        if not BatchGenerator.ready(queue, now_ms, active):
            return False
        in_flight = BatchGenerator.take(queue, active.batch_size)
        count = len(in_flight)
        last_dispatched_batch_size = count
        batch_sizes.append(count)
        batch_count += 1
        service_ms = cfg.batch_overhead_ms + count * cfg.per_event_service_ms
        for start_ms, end_ms, factor in cfg.slowdowns:
            if start_ms <= now_ms < end_ms:
                service_ms *= factor
        if cfg.service_noise_sigma:
            sigma = cfg.service_noise_sigma
            service_ms *= noise.lognormvariate(-sigma * sigma / 2, sigma)
        if cfg.stall_probability and noise.random() < cfg.stall_probability:
            service_ms += cfg.stall_ms
        completion_ms = now_ms + service_ms
        in_flight_service_ms = service_ms
        busy_intervals.append((now_ms, completion_ms))
        peak_memory = max(peak_memory, resident_memory())
        return True

    while event_cursor < len(arrivals) or queue or in_flight is not None:
        if dispatch_if_ready():
            continue

        candidates: list[float] = []
        if event_cursor < len(arrivals):
            candidates.append(arrivals[event_cursor])
        if completion_ms is not None:
            candidates.append(completion_ms)
        if next_monitor_ms > now_ms:
            candidates.append(next_monitor_ms)
        if in_flight is None and queue:
            timeout_ms = queue[0].arrival_ms + controller.config.max_wait_ms
            if timeout_ms > now_ms + 1e-9:
                candidates.append(timeout_ms)
            else:
                # The timeout became due after a controller update.
                candidates.append(now_ms)

        if not candidates:
            break
        next_time = min(candidates)
        if next_time < now_ms:
            raise RuntimeError("simulation clock moved backwards")
        now_ms = next_time

        if completion_ms is not None and completion_ms <= now_ms:
            assert in_flight is not None
            completed += len(in_flight)
            latencies.extend(now_ms - event.arrival_ms for event in in_flight)
            completion_times.extend(now_ms for _ in in_flight)
            service_since_update.append((len(in_flight), in_flight_service_ms))
            in_flight = None
            completion_ms = None

        while event_cursor < len(arrivals) and arrivals[event_cursor] <= now_ms:
            active = controller.config
            residual = completion_ms - now_ms if completion_ms is not None else 0.0
            if gate.admit(len(queue), active.batch_size, active.max_wait_ms, residual, now_ms - arrivals[event_cursor]):
                queue.append(_Event(event_cursor, arrivals[event_cursor]))
            event_cursor += 1
            arrivals_since_update += 1

        peak_queue = max(peak_queue, len(queue))
        peak_memory = max(peak_memory, resident_memory())

        if now_ms >= next_monitor_ms:
            window_start = max(0.0, now_ms - cfg.monitor_interval_ms)
            busy_ms = sum(
                max(0.0, min(end, now_ms) - max(start, window_start))
                for start, end in busy_intervals
            )
            utilization = busy_ms / max(1e-9, now_ms - window_start)
            memory = resident_memory()
            snapshot = _make_snapshot(
                now_ms=now_ms,
                queue=queue,
                queue_growth=len(queue) - last_queue_length,
                latencies=latencies,
                cpu_utilization=utilization,
                memory_bytes=memory,
                config=cfg,
                arrivals=arrivals_since_update,
                interval_ms=now_ms - last_update_ms,
                service_samples=tuple(service_since_update),
            )
            arrivals_since_update = 0
            service_since_update.clear()
            last_update_ms = now_ms
            previous = controller.config
            updated = controller.update(snapshot)
            gate.observe(snapshot)
            if controller_trace is not None:
                if updated.batch_size != previous.batch_size or updated.max_wait_ms != previous.max_wait_ms:
                    actions = []
                    if updated.batch_size != previous.batch_size:
                        actions.append(f"batch {previous.batch_size}->{updated.batch_size}")
                    if updated.max_wait_ms != previous.max_wait_ms:
                        actions.append(f"wait {previous.max_wait_ms:g}->{updated.max_wait_ms:g} ms")
                    decision = "; ".join(actions)
                else:
                    decision = "hold"
                controller_trace.append({
                    "time_ms": now_ms,
                    "queue_length": len(queue),
                    "queue_growth": snapshot.queue_growth,
                    "target_batch_size": updated.batch_size,
                    "actual_batch_size": last_dispatched_batch_size,
                    "max_wait_ms": updated.max_wait_ms,
                    "simulated_cpu_utilization": snapshot.cpu_utilization,
                    "simulated_memory_bytes": memory,
                    "decision": decision,
                })
            last_queue_length = len(queue)
            while next_monitor_ms <= now_ms:
                next_monitor_ms += cfg.monitor_interval_ms

    elapsed_ms = max(now_ms, 1e-9)
    cpu_busy_ms = sum(end - start for start, end in busy_intervals)
    deadline_misses = sum(value > cfg.latency_target_ms for value in latencies)
    active = controller.config
    stream_end_ms = workload.duration_s * 1000.0
    completed_by_stream_end = sum(t <= stream_end_ms for t in completion_times)
    return SimulationResult(
        workload=workload.name,
        policy=policy_name,
        seed=seed,
        generated_events=len(arrivals),
        completed_events=completed,
        batches=batch_count,
        simulated_elapsed_ms=elapsed_ms,
        throughput_per_s=completed / (elapsed_ms / 1000.0),
        streaming_throughput_per_s=completed_by_stream_end / workload.duration_s,
        completed_by_stream_end=completed_by_stream_end,
        mean_latency_ms=sum(latencies) / max(1, len(latencies)),
        p95_latency_ms=_percentile(latencies, 0.95),
        max_latency_ms=max(latencies, default=0.0),
        deadline_violation_rate=deadline_misses / max(1, len(latencies)),
        modeled_cpu_utilization=min(1.0, cpu_busy_ms / elapsed_ms),
        peak_modeled_memory_bytes=peak_memory,
        peak_queue_length=peak_queue,
        mean_batch_size=sum(batch_sizes) / max(1, len(batch_sizes)),
        final_batch_size=active.batch_size,
        final_max_wait_ms=active.max_wait_ms,
    )


def fixed_factory(config: SimulationConfig) -> Controller:
    return FixedController(
        AdaptiveConfig(config.initial_batch_size, config.initial_max_wait_ms)
    )
