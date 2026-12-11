"""Seeded synthetic arrival workloads for repeatable experiments."""

from __future__ import annotations

import csv
import math
import random
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RateSegment:
    start_s: float
    end_s: float
    rate_per_s: float


@dataclass(frozen=True)
class Workload:
    name: str
    duration_s: float
    segments: tuple[RateSegment, ...]

    def arrivals_ms(self, seed: int) -> list[float]:
        """Generate a Poisson arrival process within each rate segment."""
        rng = random.Random(seed)
        arrivals: list[float] = []
        event_id = 0
        for segment in self.segments:
            if segment.rate_per_s <= 0:
                continue
            t = segment.start_s
            while True:
                t += rng.expovariate(segment.rate_per_s)
                if t >= segment.end_s:
                    break
                arrivals.append(t * 1000.0)
                event_id += 1
        return arrivals


def standard_workloads(duration_s: float = 15.0) -> tuple[Workload, ...]:
    """Return steady, ramp/step, bursty, and sinusoidal-rate workloads."""
    half = duration_s / 2.0
    burst_start = duration_s * 0.25
    burst_end = duration_s * 0.48
    second_start = duration_s * 0.68
    sinusoidal: list[RateSegment] = []
    step_s = 1.0
    t = 0.0
    while t < duration_s:
        end = min(duration_s, t + step_s)
        center = (t + end) / 2.0
        rate = 500.0 + 900.0 * (0.5 + 0.5 * math.sin(2 * math.pi * center / duration_s))
        sinusoidal.append(RateSegment(t, end, rate))
        t = end

    return (
        Workload("steady", duration_s, (RateSegment(0.0, duration_s, 900.0),)),
        Workload(
            "step",
            duration_s,
            (
                RateSegment(0.0, half, 500.0),
                RateSegment(half, duration_s, 1900.0),
            ),
        ),
        Workload(
            "bursty",
            duration_s,
            (
                RateSegment(0.0, burst_start, 500.0),
                RateSegment(burst_start, burst_end, 2500.0),
                RateSegment(burst_end, second_start, 600.0),
                RateSegment(second_start, duration_s * 0.82, 2100.0),
                RateSegment(duration_s * 0.82, duration_s, 500.0),
            ),
        ),
        Workload("sinusoidal", duration_s, tuple(sinusoidal)),
    )


def capacity_per_s(batch_overhead_ms: float, per_event_ms: float, batch_size: int = 128) -> float:
    """Throughput of back-to-back full batches, b / (h + c*b), in events/s."""
    return 1000.0 * batch_size / (batch_overhead_ms + per_event_ms * batch_size)


def heldout_workloads(capacity: float, duration_s: float = 15.0, shape_seed: int = 2027) -> tuple[Workload, ...]:
    """Shapes never used while designing the controllers, scaled to ``capacity``.

    ``shape_seed`` fixes the random on/off and noise pattern, so every policy
    and arrival seed sees the same shape; arrivals still vary with the seed.
    """
    rng = random.Random(shape_seed)

    def piecewise(step_s: float, level) -> tuple[RateSegment, ...]:
        segments, t = [], 0.0
        while t < duration_s - 1e-9:
            end = min(duration_s, t + step_s)
            segments.append(RateSegment(t, end, capacity * level((t + end) / 2.0)))
            t = end
        return tuple(segments)

    on_off, t, high = [], 0.0, False
    while t < duration_s:
        end = min(duration_s, t + rng.expovariate(1.0))
        on_off.append(RateSegment(t, end, capacity * (0.85 if high else 0.3)))
        t, high = end, not high
    noise = [rng.gauss(0.0, 0.08) for _ in range(int(duration_s / 0.5) + 1)]

    return (
        Workload("ramp", duration_s, piecewise(0.5, lambda m: 0.2 + 0.7 * m / duration_s)),
        Workload("onoff", duration_s, tuple(on_off)),
        Workload("flash", duration_s, (
            RateSegment(0.0, 6.0, 0.4 * capacity),
            RateSegment(6.0, 7.5, 1.2 * capacity),
            RateSegment(7.5, duration_s, 0.4 * capacity),
        )),
        Workload("diurnal", duration_s, piecewise(0.5, lambda m: max(0.05, 0.55 + 0.3 * math.sin(
            2 * math.pi * m / duration_s - math.pi / 2) + noise[int(m / 0.5)]))),
    )


def trace_workload(path: Path, day: int, capacity: float, duration_s: float = 15.0, mean_load: float = 0.6) -> Workload:
    """One day of a recorded request log, compressed into ``duration_s`` seconds.

    The file holds requests per minute. The shape (and so the peaks) is the
    recorded one; the mean rate is set to ``mean_load`` times ``capacity``.
    Within a minute arrivals are Poisson, because the log has 1 s resolution.
    """
    with path.open(encoding="utf-8") as file:
        counts = [int(row["requests"]) for row in csv.DictReader(file) if int(row["day"]) == day]
    if not counts:
        raise ValueError(f"no data for day {day}")
    step = duration_s / len(counts)
    scale = mean_load * capacity * len(counts) / sum(counts)
    return Workload(f"nasa_{day}", duration_s, tuple(
        RateSegment(i * step, (i + 1) * step, n * scale) for i, n in enumerate(counts)
    ))
