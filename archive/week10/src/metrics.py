"""Measured event and resource metrics; no synthetic result generation."""

from __future__ import annotations

from dataclasses import dataclass, field
import statistics
import time


@dataclass
class MetricsCollector:
    latencies_ms: list[float] = field(default_factory=list)
    completed: int = 0
    started_ns: int | None = None
    finished_ns: int | None = None
    queue_samples: list[tuple[float, int]] = field(default_factory=list)
    batch_samples: list[tuple[float, int]] = field(default_factory=list)
    cpu_samples_pct: list[float] = field(default_factory=list)
    system_cpu_samples_pct: list[float] = field(default_factory=list)
    process_memory_samples_mb: list[float] = field(default_factory=list)
    system_memory_samples_pct: list[float] = field(default_factory=list)

    def start(self) -> None:
        self.started_ns = time.monotonic_ns()

    def finish(self) -> None:
        self.finished_ns = time.monotonic_ns()

    def record_completion(self, admitted_ns: int, completed_ns: int | None = None) -> None:
        done = time.monotonic_ns() if completed_ns is None else completed_ns
        self.latencies_ms.append(max(0, done - admitted_ns) / 1_000_000)
        self.completed += 1

    def record_batch(self, size: int, timestamp_ns: int | None = None) -> None:
        t = time.monotonic_ns() if timestamp_ns is None else timestamp_ns
        self.batch_samples.append((t / 1_000_000_000, size))

    def record_queue(self, size: int, timestamp_ns: int | None = None) -> None:
        t = time.monotonic_ns() if timestamp_ns is None else timestamp_ns
        self.queue_samples.append((t / 1_000_000_000, size))

    @staticmethod
    def _percentile(values: list[float], p: float) -> float | None:
        if not values:
            return None
        ordered = sorted(values)
        index = (len(ordered) - 1) * p
        lower = int(index)
        upper = min(lower + 1, len(ordered) - 1)
        return ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower)

    def summary(self, dropped: int = 0, unfinished: int = 0,
                actual_arrival_rate: float | None = None) -> dict[str, float | int | None]:
        elapsed = ((self.finished_ns or time.monotonic_ns()) - self.started_ns) / 1e9 if self.started_ns else 0.0
        elapsed = max(elapsed, 0.0)
        lat = self.latencies_ms
        return {
            "throughput_events_sec": self.completed / elapsed if elapsed else 0.0,
            "average_latency_ms": statistics.fmean(lat) if lat else None,
            "p50_latency_ms": self._percentile(lat, .50),
            "p95_latency_ms": self._percentile(lat, .95),
            "p99_latency_ms": self._percentile(lat, .99),
            "completed_events": self.completed,
            "dropped_events": dropped,
            "unfinished_events": unfinished,
            "actual_arrival_rate_events_sec": actual_arrival_rate,
            "total_duration_sec": elapsed,
            "mean_cpu_pct": statistics.fmean(self.cpu_samples_pct) if self.cpu_samples_pct else None,
            "mean_system_cpu_pct": statistics.fmean(self.system_cpu_samples_pct) if self.system_cpu_samples_pct else None,
            "mean_process_memory_mb": statistics.fmean(self.process_memory_samples_mb) if self.process_memory_samples_mb else None,
            "peak_process_memory_mb": max(self.process_memory_samples_mb, default=None),
            "mean_system_memory_pct": statistics.fmean(self.system_memory_samples_pct) if self.system_memory_samples_pct else None,
            "peak_queue_length": max((size for _, size in self.queue_samples), default=0),
        }
