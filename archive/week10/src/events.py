"""Synthetic event generation with reproducible inter-arrival timing."""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass
from typing import AsyncIterator


@dataclass(frozen=True, slots=True)
class Event:
    event_id: int
    generated_ns: int
    payload: bytes


async def poisson_events(rate_per_sec: float, duration_sec: float, seed: int = 0,
                         payload_bytes: int = 128) -> AsyncIterator[Event]:
    """Yield events with exponential inter-arrival times at a target mean rate.

    The requested rate is only a generator parameter. Actual successful
    admissions and their observed rate must be reported by the experiment.
    """
    if rate_per_sec <= 0 or duration_sec < 0 or payload_bytes < 0:
        raise ValueError("rate must be positive; duration and payload size non-negative")
    rng = random.Random(seed)
    start = time.monotonic()
    end = start + duration_sec
    event_id = 0
    while True:
        delay = rng.expovariate(rate_per_sec)
        deadline = time.monotonic() + delay
        if deadline >= end:
            return
        await asyncio.sleep(max(0.0, deadline - time.monotonic()))
        now = time.monotonic()
        if now >= end:
            return
        yield Event(event_id, time.monotonic_ns(), bytes(payload_bytes))
        event_id += 1
