import asyncio

import pytest

from src.batching import FIXED_BATCH_SIZES, collect_batch
from src.events import Event
from src.metrics import MetricsCollector
from src.queueing import BoundedEventQueue


def test_fixed_batch_sizes_are_configured():
    assert FIXED_BATCH_SIZES == (1, 10, 50, 100, 500)


@pytest.mark.parametrize("size", [0, -1])
def test_rejects_invalid_batch_boundary(size):
    async def run():
        await collect_batch(asyncio.Queue().get, size, .1)
    with pytest.raises(ValueError):
        asyncio.run(run())


def test_bounded_queue_admission_and_drop_count():
    q = BoundedEventQueue(1)
    assert q.admit_nowait(Event(1, 0, b"a"))
    assert not q.admit_nowait(Event(2, 0, b"b"))
    assert q.qsize == 1 and q.dropped == 1


def test_timeout_returns_partial_batch():
    async def run():
        q = asyncio.Queue()
        await q.put(1)
        return await collect_batch(q.get, 5, .01)
    assert asyncio.run(run()) == [1]


def test_metrics_latency_and_percentiles():
    metrics = MetricsCollector(started_ns=1_000_000_000, finished_ns=2_000_000_000)
    for i, ms in enumerate((10, 20, 30, 40)):
        metrics.record_completion(1_000_000_000, 1_000_000_000 + ms * 1_000_000)
    result = metrics.summary()
    assert result["completed_events"] == 4
    assert result["average_latency_ms"] == 25
    assert result["p50_latency_ms"] == 25


def test_event_accounting_fields_are_explicit():
    metrics = MetricsCollector(completed=3)
    result = metrics.summary(dropped=2, unfinished=1)
    assert result["completed_events"] + result["dropped_events"] + result["unfinished_events"] == 6
