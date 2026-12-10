"""Short deterministic demonstration of Stage 2 primitives."""

import asyncio

from .batching import collect_batch
from .events import Event
from .metrics import MetricsCollector
from .queueing import BoundedEventQueue


async def main() -> None:
    queue = BoundedEventQueue(maxsize=32)
    metrics = MetricsCollector()
    metrics.start()
    for i in range(20):
        queue.admit_nowait(Event(i, 0, b"sample"))
    while queue.qsize:
        batch = await collect_batch(queue.get, batch_size=10, max_wait_sec=.02)
        metrics.record_batch(len(batch))
        for item in batch:
            metrics.record_completion(item.admitted_ns)
            queue.task_done()
    await queue.join()
    metrics.finish()
    summary = metrics.summary(dropped=queue.dropped)
    print({"smoke_only": True, "completed_events": summary["completed_events"],
           "dropped_events": summary["dropped_events"],
           "unfinished_events": summary["unfinished_events"],
           "average_latency_ms": summary["average_latency_ms"]})


if __name__ == "__main__":
    asyncio.run(main())
