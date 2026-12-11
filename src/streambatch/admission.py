"""Admission control: decide whether an arriving event enters the queue.

Batching cannot meet a latency target once the arrival rate exceeds capacity:
the backlog grows and almost every event is late. These policies turn some
events away so that the others finish in time. A rejected event counts as a
miss in every reported result.
"""

from __future__ import annotations

from typing import Protocol

from .controllers import ControlSnapshot, OnlineCostModel


class Admission(Protocol):
    def observe(self, snapshot: ControlSnapshot) -> None:
        """Learn from the measurements of one control interval."""

    def admit(self, queue_length: int, batch_size: int, max_wait_ms: float, residual_ms: float, age_ms: float) -> bool:
        """Accept an event that finds ``queue_length`` events waiting?"""

    def expired(self, age_ms: float, next_batch_size: int) -> bool:
        """Discard the oldest queued event when a batch is about to start?"""


class AdmitAll:
    def observe(self, snapshot: ControlSnapshot) -> None:
        pass

    def admit(self, queue_length: int, batch_size: int, max_wait_ms: float, residual_ms: float, age_ms: float) -> bool:
        return True

    def expired(self, age_ms: float, next_batch_size: int) -> bool:
        return False


class QueueCap(AdmitAll):
    """Baseline: reject when a hand-picked number of events is waiting."""

    def __init__(self, limit: int) -> None:
        self.limit = limit

    def admit(self, queue_length: int, batch_size: int, max_wait_ms: float, residual_ms: float, age_ms: float) -> bool:
        return queue_length < self.limit


class DropExpired(AdmitAll):
    """Baseline: admit all, discard events already past the target."""

    def __init__(self, target_ms: float) -> None:
        self.target_ms = target_ms

    def expired(self, age_ms: float, next_batch_size: int) -> bool:
        return age_ms > self.target_ms


class _ModelBased(AdmitAll):
    def __init__(self, target_ms: float, margin: float = 0.85, prior_h_ms: float = 2.0, prior_c_ms: float = 0.48) -> None:
        if not 0 < margin <= 1:
            raise ValueError("margin must be in (0, 1]")
        self.limit_ms = target_ms * margin
        self.model = OnlineCostModel(prior_h_ms, prior_c_ms)

    def observe(self, snapshot: ControlSnapshot) -> None:
        self.model.observe(snapshot)


class EarlyDrop(_ModelBased):
    """Strong baseline after Nexus: discard queued events that the next batch cannot finish in time."""

    def expired(self, age_ms: float, next_batch_size: int) -> bool:
        return age_ms + self.model.h_ms + self.model.c_ms * next_batch_size > self.limit_ms


class PredictiveAdmission(_ModelBased):
    """RA-Adm without its guard: admit an event only if its predicted completion meets the target.

    Uses the same online estimates (rate, h, c) as RA-Opt, so the queue limit it
    implies follows changes in speed and needs no hand-picked queue length.
    """

    def predicted_latency_ms(
        self, queue_length: int, batch_size: int, max_wait_ms: float, residual_ms: float, age_ms: float
    ) -> float:
        h, c = self.model.h_ms, self.model.c_ms
        batches_ahead, position = divmod(queue_length, batch_size)
        until_start = residual_ms + batches_ahead * (h + c * batch_size)
        if batches_ahead == 0:
            # may have to wait for the timeout; queued events only shorten this
            until_start = max(until_start, max_wait_ms)
        rate = self.model.rate_per_ms or 0.0
        own_batch = min(batch_size, position + 1 + rate * until_start)
        return age_ms + until_start + h + c * own_batch

    def admit(self, queue_length: int, batch_size: int, max_wait_ms: float, residual_ms: float, age_ms: float) -> bool:
        return self.predicted_latency_ms(queue_length, batch_size, max_wait_ms, residual_ms, age_ms) <= self.limit_ms


class GuardedAdmission(PredictiveAdmission):
    """RA-Adm: predictive admission, plus early drop of admitted events that a
    stall or a wrong prediction has made hopeless."""

    expired = EarlyDrop.expired
