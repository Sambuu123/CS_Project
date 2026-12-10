from __future__ import annotations

import unittest

from streambatch import (
    AdaptiveConfig,
    BatchGenerator,
    FIFOEventQueue,
    FixedController,
    LatencyOnlyController,
    ResourceAwareController,
    SimulationConfig,
    run_simulation,
    standard_workloads,
)
from streambatch.controllers import ControlSnapshot
from streambatch.simulator import _Event, fixed_factory


def snapshot(**overrides: object) -> ControlSnapshot:
    values: dict[str, object] = {
        "now_ms": 500.0,
        "queue_length": 64,
        "queue_growth": 10,
        "oldest_wait_ms": 10.0,
        "recent_p95_latency_ms": 100.0,
        "cpu_utilization": 0.50,
        "memory_bytes": 100_000,
        "memory_budget_bytes": 1_000_000,
    }
    values.update(overrides)
    return ControlSnapshot(**values)  # type: ignore[arg-type]


class BatchAndQueueTests(unittest.TestCase):
    def test_fifo_queue_preserves_arrival_order(self) -> None:
        queue = FIFOEventQueue()
        for event_id in (9, 2, 7):
            queue.append(_Event(event_id, float(event_id)))
        self.assertEqual([queue.popleft().event_id for _ in range(3)], [9, 2, 7])

    def test_batch_generator_respects_size_and_timeout(self) -> None:
        queue = FIFOEventQueue()
        queue.extend(_Event(i, 0.0) for i in range(3))
        target = AdaptiveConfig(batch_size=2, max_wait_ms=20.0)
        self.assertTrue(BatchGenerator.ready(queue, 0.0, target))
        self.assertEqual([e.event_id for e in BatchGenerator.take(queue, 2)], [0, 1])
        self.assertFalse(BatchGenerator.ready(queue, 19.0, target))
        self.assertTrue(BatchGenerator.ready(queue, 20.0, target))
        self.assertEqual([e.event_id for e in BatchGenerator.take(queue, 2)], [2])


class ControllerBoundaryTests(unittest.TestCase):
    def test_latency_controller_batch_and_wait_minimums(self) -> None:
        controller = LatencyOnlyController(
            AdaptiveConfig(8, 2), latency_target_ms=250,
        )
        updated = controller.update(snapshot(recent_p95_latency_ms=251))
        self.assertEqual(updated, AdaptiveConfig(8, 2))

    def test_latency_controller_batch_maximum(self) -> None:
        controller = LatencyOnlyController(
            AdaptiveConfig(128, 20), latency_target_ms=250,
        )
        self.assertEqual(
            controller.update(snapshot(recent_p95_latency_ms=0)),
            AdaptiveConfig(128, 20),
        )

    def test_waiting_threshold_never_exceeds_configured_maximum(self) -> None:
        controller = ResourceAwareController(
            AdaptiveConfig(32, 100), latency_target_ms=250,
            memory_budget_bytes=1_000_000,
        )
        self.assertEqual(controller.update(snapshot()), AdaptiveConfig(40, 100))

    def test_memory_pressure_at_threshold_reduces_configuration(self) -> None:
        controller = ResourceAwareController(
            AdaptiveConfig(32, 20), latency_target_ms=250,
            memory_budget_bytes=1_000_000,
        )
        self.assertEqual(
            controller.update(snapshot(memory_bytes=750_000)),
            AdaptiveConfig(24, 18),
        )

    def test_queue_growth_with_cpu_headroom_grows_batch(self) -> None:
        controller = ResourceAwareController(
            AdaptiveConfig(32, 20), latency_target_ms=250,
            memory_budget_bytes=1_000_000,
        )
        self.assertEqual(controller.update(snapshot()), AdaptiveConfig(40, 20))

    def test_high_cpu_without_large_backlog_does_not_grow_batch(self) -> None:
        controller = ResourceAwareController(
            AdaptiveConfig(32, 20), latency_target_ms=250,
            memory_budget_bytes=1_000_000,
        )
        updated = controller.update(snapshot(cpu_utilization=0.90, queue_length=63))
        self.assertEqual(updated, AdaptiveConfig(32, 20))

    def test_high_cpu_with_two_batch_backlog_can_grow_batch(self) -> None:
        controller = ResourceAwareController(
            AdaptiveConfig(32, 20), latency_target_ms=250,
            memory_budget_bytes=1_000_000,
        )
        updated = controller.update(snapshot(cpu_utilization=0.90, queue_length=64))
        self.assertEqual(updated, AdaptiveConfig(40, 20))

    def test_fixed_controller_is_unchanged(self) -> None:
        initial = AdaptiveConfig(32, 20)
        self.assertEqual(FixedController(initial).update(snapshot()), initial)


class ExperimentIntegrityTests(unittest.TestCase):
    def test_all_controllers_conserve_events_and_repeat_by_seed(self) -> None:
        workload = standard_workloads()[0]
        for name, factory in (
            ("fixed", fixed_factory),
            ("latency_only", self._latency_factory),
            ("resource_aware", self._resource_factory),
        ):
            first = run_simulation(workload, 19, factory, policy_name=name)
            second = run_simulation(workload, 19, factory, policy_name=name)
            self.assertEqual(first, second)
            self.assertEqual(first.generated_events, first.completed_events)

    @staticmethod
    def _latency_factory(cfg: SimulationConfig) -> LatencyOnlyController:
        return LatencyOnlyController(
            AdaptiveConfig(cfg.initial_batch_size, cfg.initial_max_wait_ms),
            latency_target_ms=cfg.latency_target_ms,
        )

    @staticmethod
    def _resource_factory(cfg: SimulationConfig) -> ResourceAwareController:
        return ResourceAwareController(
            AdaptiveConfig(cfg.initial_batch_size, cfg.initial_max_wait_ms),
            latency_target_ms=cfg.latency_target_ms,
            memory_budget_bytes=cfg.memory_budget_bytes,
        )


if __name__ == "__main__":
    unittest.main()
