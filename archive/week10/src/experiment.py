"""Reproducible local runner for fixed and adaptive batching experiments."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, dataclass
import csv
import json
import platform
import random
import sys
import time
from pathlib import Path
from typing import Any

import psutil

from .controllers import QueueBatchController, ResourceAwareBatchController, decision_dicts
from .events import Event
from .metrics import MetricsCollector
from .queueing import BoundedEventQueue
from .batching import FIXED_BATCH_SIZES


SCENARIOS = ("low", "medium", "high", "burst", "variable")
MAX_RATES = {"low": 100.0, "medium": 1000.0, "high": 5000.0,
             "burst": 10000.0, "variable": 8000.0}


@dataclass(frozen=True)
class RunConfig:
    scenario: str
    algorithm: str
    duration_sec: float = 10.0
    warmup_events: int = 20
    repeat: int = 0
    seed: int = 1000
    fixed_batch_size: int | None = None
    queue_maxsize: int = 5000
    max_wait_sec: float = 0.02
    monitor_interval_sec: float = 0.05
    cpu_iterations_per_event: int = 50
    target_latency_ms: float = 100.0


def target_rate(scenario: str, elapsed: float, duration: float) -> float:
    if scenario == "low":
        return 100.0
    if scenario == "medium":
        return 1000.0
    if scenario == "high":
        return 5000.0
    if scenario == "burst":
        return 1000.0 if elapsed < duration / 2 else 10000.0
    if scenario == "variable":
        phase = (elapsed / max(duration, 1e-9)) % 1.0
        triangle = 1.0 - abs(2.0 * phase - 1.0)
        return 500.0 + 7500.0 * triangle
    raise ValueError(f"unknown scenario: {scenario}")


def arrival_schedule(scenario: str, duration: float, seed: int) -> list[float]:
    """Generate deterministic nonhomogeneous Poisson arrival offsets by thinning."""
    if scenario not in SCENARIOS or duration < 0:
        raise ValueError("unknown scenario or negative duration")
    rng = random.Random(seed)
    cap = MAX_RATES[scenario]
    offsets: list[float] = []
    t = 0.0
    while True:
        t += rng.expovariate(cap)
        if t >= duration:
            break
        if rng.random() < target_rate(scenario, t, duration) / cap:
            offsets.append(t)
    return offsets


async def process_batch(items: list, cpu_iterations_per_event: int) -> None:
    """Shared processing workload used unchanged by every algorithm."""
    for item in items:
        value = item.event.payload
        for _ in range(cpu_iterations_per_event):
            value = str(hash(value)).encode()
    await asyncio.sleep(0)


def system_information() -> dict[str, Any]:
    vm = psutil.virtual_memory()
    return {"python": sys.version, "platform": platform.platform(),
            "processor": platform.processor(), "logical_cpu_count": psutil.cpu_count(),
            "physical_cpu_count": psutil.cpu_count(logical=False),
            "system_total_memory_mb": round(vm.total / (1024 ** 2), 2)}


def configurations(scenario: str, duration_sec: float, repeats: int,
                   seed: int = 1000, **kwargs) -> list[RunConfig]:
    result: list[RunConfig] = []
    for repeat in range(repeats):
        run_seed = seed + repeat
        for fixed_size in FIXED_BATCH_SIZES:
            result.append(RunConfig(scenario, "fixed", duration_sec, repeat=repeat,
                                    seed=run_seed, fixed_batch_size=fixed_size, **kwargs))
        result.extend((RunConfig(scenario, "queue", duration_sec, repeat=repeat,
                                 seed=run_seed, **kwargs),
                       RunConfig(scenario, "resource", duration_sec, repeat=repeat,
                                 seed=run_seed, **kwargs)))
    return result


async def run_one(config: RunConfig) -> tuple[dict, list[dict], list[dict]]:
    if config.scenario not in SCENARIOS or config.duration_sec <= 0:
        raise ValueError("scenario must be known and duration positive")
    if config.algorithm not in ("fixed", "queue", "resource"):
        raise ValueError("algorithm must be fixed, queue, or resource")
    if config.algorithm == "fixed" and (config.fixed_batch_size is None or config.fixed_batch_size < 1):
        raise ValueError("fixed algorithm requires a positive fixed_batch_size")
    queue = BoundedEventQueue(config.queue_maxsize)
    metrics = MetricsCollector()
    process = psutil.Process()
    if config.algorithm == "queue":
        controller = QueueBatchController(initial=10, minimum=1, maximum=500)
    elif config.algorithm == "resource":
        controller = ResourceAwareBatchController(initial=10, minimum=1, maximum=500,
                                                   target_latency_ms=config.target_latency_ms)
    else:
        controller = None
    # Warm-up uses the identical processor and payload shape, before timed data.
    warmup = [type("WarmItem", (), {"event": Event(i, 0, bytes(128))})()
              for i in range(config.warmup_events)]
    await process_batch(warmup, config.cpu_iterations_per_event)

    generated = admitted = 0
    producer_done = asyncio.Event()
    samples: list[dict] = []
    offsets = arrival_schedule(config.scenario, config.duration_sec, config.seed)
    metrics.start()
    start_mono = time.monotonic()

    async def producer() -> None:
        nonlocal generated, admitted
        for offset in offsets:
            deadline = start_mono + offset
            await asyncio.sleep(max(0, deadline - time.monotonic()))
            ev = Event(generated, time.monotonic_ns(), bytes(128))
            generated += 1
            if queue.admit_nowait(ev):
                admitted += 1
        producer_done.set()

    async def monitor() -> None:
        nonlocal last_q, last_sample_t
        process.cpu_percent(None)
        psutil.cpu_percent(None)
        while not producer_done.is_set() or queue.qsize:
            await asyncio.sleep(config.monitor_interval_sec)
            now = time.monotonic()
            qlen = queue.qsize
            growth = (qlen - last_q) / max(now - last_sample_t, 1e-9)
            last_q, last_sample_t = qlen, now
            cpu = process.cpu_percent(None)
            system_cpu = psutil.cpu_percent(None)
            memory = process.memory_info().rss / (1024 ** 2)
            system_memory = psutil.virtual_memory().percent
            metrics.cpu_samples_pct.append(cpu)
            metrics.system_cpu_samples_pct.append(system_cpu)
            metrics.process_memory_samples_mb.append(memory)
            metrics.system_memory_samples_pct.append(system_memory)
            metrics.record_queue(qlen)
            latency = (sum(metrics.latencies_ms[-100:]) / len(metrics.latencies_ms[-100:])
                       if metrics.latencies_ms else 0.0)
            samples.append({"timestamp_sec": now - start_mono, "sample_type": "resource",
                            "queue_length": qlen, "batch_size": None,
                            "cpu_process_pct": cpu, "cpu_system_pct": system_cpu,
                            "process_memory_mb": memory, "system_memory_pct": system_memory,
                            "queue_growth_per_sec": growth})
            if isinstance(controller, QueueBatchController):
                controller.observe(qlen, now)
            elif isinstance(controller, ResourceAwareBatchController):
                controller.observe(cpu_pct=cpu, process_memory_mb=memory,
                                   queue_length=qlen, queue_growth_per_sec=growth,
                                   recent_latency_ms=latency, now=now)

    last_q, last_sample_t = 0, start_mono

    async def consumer() -> None:
        while True:
            try:
                first = await asyncio.wait_for(queue.get(), timeout=config.monitor_interval_sec)
            except TimeoutError:
                if producer_done.is_set() and queue.qsize == 0:
                    return
                continue
            batch = [first]
            batch_start = time.monotonic()
            while True:
                desired = (controller.current if controller else config.fixed_batch_size)
                if len(batch) >= desired or time.monotonic() - batch_start >= config.max_wait_sec:
                    break
                remaining = config.max_wait_sec - (time.monotonic() - batch_start)
                if producer_done.is_set() and queue.qsize == 0:
                    break
                try:
                    batch.append(await asyncio.wait_for(queue.get(), timeout=min(remaining, config.monitor_interval_sec)))
                except TimeoutError:
                    if time.monotonic() - batch_start >= config.max_wait_sec:
                        break
            await process_batch(batch, config.cpu_iterations_per_event)
            completed_ns = time.monotonic_ns()
            metrics.record_batch(len(batch), completed_ns)
            samples.append({"timestamp_sec": completed_ns / 1e9 - start_mono,
                            "sample_type": "batch", "queue_length": queue.qsize,
                            "batch_size": len(batch), "cpu_process_pct": None,
                            "cpu_system_pct": None, "process_memory_mb": None,
                            "system_memory_pct": None, "queue_growth_per_sec": None})
            for item in batch:
                metrics.record_completion(item.admitted_ns, completed_ns)
                queue.task_done()

    producer_task = asyncio.create_task(producer())
    monitor_task = asyncio.create_task(monitor())
    consumer_task = asyncio.create_task(consumer())
    await producer_task
    await consumer_task
    await queue.join()
    await monitor_task
    metrics.finish()
    unfinished = queue.qsize
    actual_rate = admitted / config.duration_sec
    summary = metrics.summary(dropped=queue.dropped, unfinished=unfinished,
                              actual_arrival_rate=actual_rate)
    summary.update({"scenario": config.scenario, "algorithm": config.algorithm,
                    "fixed_batch_size": config.fixed_batch_size,
                    "repeat": config.repeat, "seed": config.seed,
                    "target_duration_sec": config.duration_sec,
                    "warmup_events": config.warmup_events,
                    "generated_events": generated, "admitted_events": admitted,
                    "schedule_events": len(offsets),
                    "actual_generated_rate_events_sec": generated / config.duration_sec,
                    "target_latency_ms": config.target_latency_ms,
                    "config_json": json.dumps(asdict(config), sort_keys=True),
                    "system_json": json.dumps(system_information(), sort_keys=True)})
    decisions = decision_dicts(controller) if controller else []
    for decision in decisions:
        decision.update({"scenario": config.scenario, "algorithm": config.algorithm,
                         "repeat": config.repeat, "seed": config.seed})
    for sample in samples:
        sample.update({"scenario": config.scenario, "algorithm": config.algorithm,
                       "fixed_batch_size": config.fixed_batch_size,
                       "repeat": config.repeat, "seed": config.seed})
    return summary, samples, decisions


def write_csv(records: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not records:
        path.write_text("", encoding="utf-8")
        return
    # Keep CSV writing available in minimal Python environments; pandas is
    # only needed for optional downstream analysis, not for experiment runs.
    fields = list(dict.fromkeys(key for record in records for key in record))
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)


async def run_matrix(configs: list[RunConfig], outdir: Path) -> None:
    rows, series, decisions = [], [], []
    for index, config in enumerate(configs, start=1):
        print(f"[{index}/{len(configs)}] {config.scenario} {config.algorithm}"
              f" batch={config.fixed_batch_size} repeat={config.repeat}", flush=True)
        row, timeline, changes = await run_one(config)
        rows.append(row)
        series.extend(timeline)
        decisions.extend(changes)
    write_csv(rows, outdir / "raw_results.csv")
    write_csv(series, outdir / "timeseries.csv")
    write_csv(decisions, outdir / "controller_decisions.csv")
    (outdir / "run_metadata.json").write_text(json.dumps({
        "system": system_information(), "configuration_count": len(configs),
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "configs": [asdict(c) for c in configs]}, indent=2), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS, action="append")
    parser.add_argument("--duration", type=float, default=10.0)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--seed", type=int, default=1000)
    parser.add_argument("--outdir", type=Path, default=Path("results"))
    parser.add_argument("--cpu-iterations", type=int, default=50)
    parser.add_argument("--max-wait", type=float, default=.02)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be >= 1")
    scenarios = args.scenario or list(SCENARIOS)
    configs = []
    for scenario in scenarios:
        configs.extend(configurations(scenario, args.duration, args.repeats,
                                      seed=args.seed, cpu_iterations_per_event=args.cpu_iterations,
                                      max_wait_sec=args.max_wait))
    asyncio.run(run_matrix(configs, args.outdir))


if __name__ == "__main__":
    main()
