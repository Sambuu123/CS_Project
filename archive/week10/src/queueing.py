"""Bounded queue that timestamps successful admission and counts drops."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import time

from .events import Event


@dataclass(frozen=True, slots=True)
class QueuedEvent:
    event: Event
    admitted_ns: int


class BoundedEventQueue:
    def __init__(self, maxsize: int) -> None:
        if maxsize <= 0:
            raise ValueError("maxsize must be positive")
        self._queue: asyncio.Queue[QueuedEvent] = asyncio.Queue(maxsize=maxsize)
        self.dropped = 0

    def admit_nowait(self, event: Event) -> bool:
        item = QueuedEvent(event, time.monotonic_ns())
        try:
            self._queue.put_nowait(item)
        except asyncio.QueueFull:
            self.dropped += 1
            return False
        return True

    async def get(self) -> QueuedEvent:
        return await self._queue.get()

    def task_done(self) -> None:
        self._queue.task_done()

    async def join(self) -> None:
        await self._queue.join()

    @property
    def qsize(self) -> int:
        return self._queue.qsize()

    @property
    def maxsize(self) -> int:
        return self._queue.maxsize
