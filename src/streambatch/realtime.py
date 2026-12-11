"""Wall-clock prototype: the same controllers driving real batch work.

One thread admits events at their scheduled arrival time, forms FIFO batches and
processes them. Each event is parsed from JSON, hashed (a synthetic CPU cost) and
inserted into SQLite; each batch ends with a durable commit, which is the real
per-batch overhead. Latency is measured from the *scheduled* arrival, so a late
loop cannot hide queueing delay.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .admission import Admission, AdmitAll
from .controllers import ControlSnapshot, Controller
from .simulator import BatchGenerator, FIFOEventQueue, SimulationConfig, _Event, _percentile
from .workloads import Workload

HASH_ITERATIONS = 2500
EVENT_BYTES = 512


@dataclass(frozen=True)
class RealtimeResult:
    workload: str
    policy: str
    seed: int
    generated_events: int
    completed_events: int
    stored_rows: int
    batches: int
    mean_latency_ms: float
    p95_latency_ms: float
    deadline_violation_rate: float
    busy_fraction: float
    process_cpu_fraction: float
    peak_buffer_bytes: int
    peak_rss_bytes: int
    peak_queue_length: int
    mean_batch_size: float
    mean_service_overhead_ms: float
    elapsed_ms: float = 0.0
    process_cpu_ms: float = 0.0


def _payload(event_id: int) -> bytes:
    body = json.dumps({"id": event_id, "value": event_id % 997, "pad": ""})
    pad = "x" * (EVENT_BYTES - len(body))
    return json.dumps({"id": event_id, "value": event_id % 997, "pad": pad}).encode()


def _rss_bytes() -> int:
    with open("/proc/self/statm", encoding="ascii") as file:
        return int(file.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")


class SqliteProcessor:
    """Process a batch and make it durable with one transaction."""

    def __init__(self, directory: Path) -> None:
        self._db = sqlite3.connect(directory / "events.db")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, value INTEGER, digest BLOB)")
        self._db.commit()

    def process(self, payloads: list[bytes]) -> None:
        rows = []
        for payload in payloads:
            record = json.loads(payload)
            digest = hashlib.pbkdf2_hmac("sha256", payload, b"streambatch", HASH_ITERATIONS)
            rows.append((record["id"], record["value"], digest))
        self._db.executemany("INSERT INTO events VALUES (?, ?, ?)", rows)
        self._db.commit()

    def count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM events").fetchone()[0]

    def close(self) -> None:
        self._db.close()


def calibrate(
    directory: Path, sizes: tuple[int, ...], repeats: int, cpu_samples: list[tuple[int, float]] | None = None
) -> list[tuple[int, float]]:
    """Return (batch size, service time in ms) samples, sizes interleaved.

    If ``cpu_samples`` is given, (batch size, process CPU ms) pairs are appended to it.
    """
    samples = []
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        processor = SqliteProcessor(Path(temp))
        next_id = 0
        for repeat in range(repeats + 1):
            for size in sizes:
                batch = [_payload(next_id + i) for i in range(size)]
                next_id += size
                start, cpu_start = time.perf_counter(), time.process_time()
                processor.process(batch)
                elapsed = (time.perf_counter() - start) * 1000.0
                cpu = (time.process_time() - cpu_start) * 1000.0
                if repeat:  # the first round only warms caches
                    samples.append((size, elapsed))
                    if cpu_samples is not None:
                        cpu_samples.append((size, cpu))
        processor.close()
    return samples


def run_realtime(
    workload: Workload,
    seed: int,
    controller_factory: Callable[[SimulationConfig], Controller],
    directory: Path,
    config: SimulationConfig | None = None,
    policy_name: str = "custom",
    admission: Admission | None = None,
) -> RealtimeResult:
    """Run one workload in real time; ``directory`` must be on a real disk."""
    cfg = config or SimulationConfig()
    arrivals = workload.arrivals_ms(seed)
    controller = controller_factory(cfg)
    gate = admission or AdmitAll()
    queue = FIFOEventQueue()
    payloads: dict[int, bytes] = {}
    latencies: list[float] = []
    batch_sizes: list[int] = []
    busy_ms = window_busy_ms = 0.0
    cursor = last_queue = peak_queue = peak_buffer = 0
    peak_rss = _rss_bytes()
    arrivals_since_update = 0
    service_since_update: list[tuple[int, float]] = []
    cpu_since_update: list[tuple[int, float]] = []

    with tempfile.TemporaryDirectory(dir=directory) as temp:
        processor = SqliteProcessor(Path(temp))
        origin = time.perf_counter()
        cpu_origin = time.process_time()
        window_start = 0.0
        next_monitor = cfg.monitor_interval_ms

        while cursor < len(arrivals) or queue:
            now = (time.perf_counter() - origin) * 1000.0
            while cursor < len(arrivals) and arrivals[cursor] <= now:
                setting = controller.config
                age = now - arrivals[cursor]
                if gate.admit(len(queue), setting.batch_size, setting.max_wait_ms, 0.0, age):
                    queue.append(_Event(cursor, arrivals[cursor]))
                    payloads[cursor] = _payload(cursor)
                cursor += 1
                arrivals_since_update += 1
            peak_queue = max(peak_queue, len(queue))
            peak_buffer = max(peak_buffer, len(queue) * EVENT_BYTES)

            if now >= next_monitor:
                snapshot = ControlSnapshot(
                    now_ms=now,
                    queue_length=len(queue),
                    queue_growth=len(queue) - last_queue,
                    oldest_wait_ms=max(0.0, now - queue[0].arrival_ms) if queue else 0.0,
                    recent_p95_latency_ms=_percentile(
                        latencies[-cfg.latency_sample_size :], 0.95
                    ),
                    cpu_utilization=min(1.0, window_busy_ms / max(1e-9, now - window_start)),
                    memory_bytes=len(queue) * EVENT_BYTES,
                    memory_budget_bytes=cfg.memory_budget_bytes,
                    arrivals=arrivals_since_update,
                    interval_ms=now - window_start,
                    service_samples=tuple(service_since_update),
                    cpu_samples=tuple(cpu_since_update),
                )
                controller.update(snapshot)
                gate.observe(snapshot)
                arrivals_since_update = 0
                service_since_update.clear()
                cpu_since_update.clear()
                last_queue = len(queue)
                window_start, window_busy_ms = now, 0.0
                peak_rss = max(peak_rss, _rss_bytes())
                while next_monitor <= now:
                    next_monitor += cfg.monitor_interval_ms

            active = controller.config
            if BatchGenerator.ready(queue, now, active):
                while queue and gate.expired(now - queue[0].arrival_ms, min(len(queue), active.batch_size)):
                    payloads.pop(queue.popleft().event_id)
                if not BatchGenerator.ready(queue, now, active):
                    continue
                batch = BatchGenerator.take(queue, active.batch_size)
                start = (time.perf_counter() - origin) * 1000.0
                cpu_start = time.process_time()
                processor.process([payloads.pop(event.event_id) for event in batch])
                cpu_batch = (time.process_time() - cpu_start) * 1000.0
                done = (time.perf_counter() - origin) * 1000.0
                busy_ms += done - start
                window_busy_ms += done - start
                batch_sizes.append(len(batch))
                service_since_update.append((len(batch), done - start))
                cpu_since_update.append((len(batch), cpu_batch))
                latencies.extend(done - event.arrival_ms for event in batch)
                continue

            wake = next_monitor
            if cursor < len(arrivals):
                wake = min(wake, arrivals[cursor])
            if queue:
                wake = min(wake, queue[0].arrival_ms + active.max_wait_ms)
            delay = wake - (time.perf_counter() - origin) * 1000.0
            if delay > 0:
                time.sleep(delay / 1000.0)

        elapsed = (time.perf_counter() - origin) * 1000.0
        cpu_ms = (time.process_time() - cpu_origin) * 1000.0
        stored = processor.count()
        processor.close()

    count = max(1, len(batch_sizes))
    return RealtimeResult(
        workload=workload.name,
        policy=policy_name,
        seed=seed,
        generated_events=len(arrivals),
        completed_events=len(latencies),
        stored_rows=stored,
        batches=len(batch_sizes),
        mean_latency_ms=sum(latencies) / max(1, len(latencies)),
        p95_latency_ms=_percentile(latencies, 0.95),
        deadline_violation_rate=sum(v > cfg.latency_target_ms for v in latencies)
        / max(1, len(latencies)),
        busy_fraction=busy_ms / elapsed,
        process_cpu_fraction=cpu_ms / elapsed,
        peak_buffer_bytes=peak_buffer,
        peak_rss_bytes=peak_rss,
        peak_queue_length=peak_queue,
        mean_batch_size=sum(batch_sizes) / count,
        mean_service_overhead_ms=(busy_ms - cfg.per_event_service_ms * len(latencies)) / count,
        elapsed_ms=elapsed,
        process_cpu_ms=cpu_ms,
    )
