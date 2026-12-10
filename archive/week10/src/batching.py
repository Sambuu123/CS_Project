"""Fixed-size batching primitives with a maximum collection wait."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

T = TypeVar("T")
FIXED_BATCH_SIZES = (1, 10, 50, 100, 500)


async def collect_batch(get: Callable[[], Awaitable[T]], batch_size: int,
                        max_wait_sec: float) -> list[T]:
    """Collect up to batch_size items, returning early after max_wait_sec.

    The first item waits without a timeout; an empty live stream has no
    batch to process. The maximum wait begins with the first received item.
    """
    if batch_size < 1:
        raise ValueError("batch_size must be at least one")
    if max_wait_sec < 0:
        raise ValueError("max_wait_sec must be non-negative")
    batch = [await get()]
    deadline = asyncio.get_running_loop().time() + max_wait_sec
    while len(batch) < batch_size:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            break
        try:
            batch.append(await asyncio.wait_for(get(), timeout=remaining))
        except TimeoutError:
            break
    return batch
