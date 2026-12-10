"""Explainable queue and resource-aware batch-size controllers."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import time


@dataclass(frozen=True, slots=True)
class Adjustment:
    timestamp_ns: int
    algorithm: str
    old_batch_size: int
    new_batch_size: int
    reason: str
    measurements: dict[str, float | int | None]


class QueueBatchController:
    """Threshold controller with separate grow/shrink bands and cooldown."""

    def __init__(self, initial: int = 10, minimum: int = 1, maximum: int = 500,
                 high_queue: int = 100, low_queue: int = 20,
                 growth_threshold_per_sec: float = 20.0,
                 cooldown_sec: float = 0.25, step_fraction: float = 0.25) -> None:
        if minimum < 1 or maximum < minimum or not minimum <= initial <= maximum:
            raise ValueError("invalid batch-size bounds")
        if low_queue < 0 or high_queue <= low_queue or cooldown_sec < 0:
            raise ValueError("invalid queue thresholds or cooldown")
        self.current = initial
        self.minimum, self.maximum = minimum, maximum
        self.high_queue, self.low_queue = high_queue, low_queue
        self.growth_threshold_per_sec = growth_threshold_per_sec
        self.cooldown_sec, self.step_fraction = cooldown_sec, step_fraction
        self._previous_queue: int | None = None
        self._previous_time: float | None = None
        self._last_adjustment = float("-inf")
        self.adjustments: list[Adjustment] = []

    def observe(self, queue_length: int, now: float | None = None) -> int:
        t = time.monotonic() if now is None else now
        has_previous = self._previous_queue is not None and self._previous_time is not None
        growth = 0.0
        if has_previous and t > self._previous_time:
            growth = (queue_length - self._previous_queue) / (t - self._previous_time)
        self._previous_queue, self._previous_time = queue_length, t
        direction, reason = 0, "hysteresis band: hold batch size"
        if queue_length >= self.high_queue or growth >= self.growth_threshold_per_sec:
            direction, reason = 1, "queue high or growing rapidly"
        elif has_previous and queue_length <= self.low_queue and growth <= 0:
            direction, reason = -1, "queue low and not growing"
        self._adjust(direction, reason, t, {"queue_length": queue_length, "queue_growth_per_sec": growth})
        return self.current

    def _adjust(self, direction: int, reason: str, now: float,
                measurements: dict[str, float | int | None]) -> None:
        if not direction or now - self._last_adjustment < self.cooldown_sec:
            return
        old = self.current
        step = max(1, round(self.current * self.step_fraction))
        self.current = min(self.maximum, self.current + step) if direction > 0 else max(self.minimum, self.current - step)
        if self.current != old:
            self._last_adjustment = now
            self.adjustments.append(Adjustment(time.monotonic_ns(), "queue", old, self.current, reason, measurements))


class ResourceAwareBatchController:
    """EMA-smoothed heuristic; high CPU by itself does not force a decrease."""

    def __init__(self, initial: int = 10, minimum: int = 1, maximum: int = 500,
                 target_latency_ms: float = 100.0, cpu_high_pct: float = 85.0,
                 memory_limit_mb: float = 512.0, queue_high: int = 100,
                 cooldown_sec: float = 0.5, smoothing_alpha: float = 0.35,
                 step_fraction: float = 0.20) -> None:
        if minimum < 1 or maximum < minimum or not minimum <= initial <= maximum:
            raise ValueError("invalid batch-size bounds")
        if target_latency_ms <= 0 or memory_limit_mb <= 0 or cooldown_sec < 0:
            raise ValueError("invalid target, memory limit, or cooldown")
        if not 0 < smoothing_alpha <= 1:
            raise ValueError("smoothing_alpha must be in (0, 1]")
        self.current = initial
        self.minimum, self.maximum = minimum, maximum
        self.target_latency_ms, self.cpu_high_pct = target_latency_ms, cpu_high_pct
        self.memory_limit_mb, self.queue_high = memory_limit_mb, queue_high
        self.cooldown_sec, self.alpha, self.step_fraction = cooldown_sec, smoothing_alpha, step_fraction
        self._smooth_latency: float | None = None
        self._smooth_cpu: float | None = None
        self._last_adjustment = float("-inf")
        self.decisions: list[Adjustment] = []

    def observe(self, *, cpu_pct: float, process_memory_mb: float,
                queue_length: int, queue_growth_per_sec: float,
                recent_latency_ms: float, now: float | None = None) -> int:
        t = time.monotonic() if now is None else now
        self._smooth_latency = self._ema(self._smooth_latency, recent_latency_ms)
        self._smooth_cpu = self._ema(self._smooth_cpu, cpu_pct)
        values = {"cpu_pct": cpu_pct, "smoothed_cpu_pct": self._smooth_cpu,
                  "process_memory_mb": process_memory_mb, "queue_length": queue_length,
                  "queue_growth_per_sec": queue_growth_per_sec,
                  "recent_latency_ms": recent_latency_ms, "smoothed_latency_ms": self._smooth_latency,
                  "target_latency_ms": self.target_latency_ms}
        if self._smooth_latency > self.target_latency_ms:
            direction, reason = -1, "smoothed latency exceeds target"
        elif process_memory_mb >= self.memory_limit_mb:
            direction, reason = -1, "process memory reached configured limit"
        elif (queue_length >= self.queue_high and queue_growth_per_sec > 0
              and process_memory_mb < self.memory_limit_mb * 0.9
              and self._smooth_cpu < self.cpu_high_pct):
            direction, reason = 1, "queue growing with latency and resource headroom"
        elif self._smooth_cpu >= self.cpu_high_pct:
            direction, reason = 0, "CPU high: hold; batch-size effect is workload-dependent"
        else:
            direction, reason = 0, "targets met; hold batch size"
        before = len(self.decisions)
        self._adjust(direction, reason, t, values)
        # Record holds and cooldown-limited decisions as well as changes.
        if len(self.decisions) == before:
            if direction and t - self._last_adjustment < self.cooldown_sec:
                reason = f"cooldown active; {reason}"
            self.decisions.append(Adjustment(int(t * 1e9), "resource", self.current,
                                             self.current, reason, values))
        return self.current

    def _ema(self, previous: float | None, value: float) -> float:
        return value if previous is None else self.alpha * value + (1 - self.alpha) * previous

    def _adjust(self, direction: int, reason: str, now: float,
                measurements: dict[str, float | int | None]) -> None:
        if not direction or now - self._last_adjustment < self.cooldown_sec:
            return
        old = self.current
        step = max(1, round(self.current * self.step_fraction))
        self.current = min(self.maximum, old + step) if direction > 0 else max(self.minimum, old - step)
        if self.current != old:
            self._last_adjustment = now
            self.decisions.append(Adjustment(int(now * 1e9), "resource", old, self.current, reason, measurements))


def decision_dicts(controller: QueueBatchController | ResourceAwareBatchController) -> list[dict]:
    return [asdict(item) for item in (controller.adjustments if isinstance(controller, QueueBatchController) else controller.decisions)]
