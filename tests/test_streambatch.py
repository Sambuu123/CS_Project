from __future__ import annotations

import unittest

from streambatch import (
    AdaptiveConfig,
    FixedController,
    LatencyOnlyController,
    ResourceAwareController,
    SimulationConfig,
    Workload,
    run_simulation,
    standard_workloads,
)
from streambatch.controllers import ControlSnapshot
from streambatch.simulator import fixed_factory
from streambatch.workloads import RateSegment


class WorkloadTests(unittest.TestCase):
    def test_seeded_arrivals_are_repeatable_and_ordered(self) -> None:
        workload = standard_workloads()[0]
        first = workload.arrivals_ms(seed=44)
        second = workload.arrivals_ms(seed=44)
        self.assertEqual(first, second)
        self.assertEqual(first, sorted(first))
        self.assertTrue(all(0 <= t < workload.duration_s * 1000 for t in first))

    def test_standard_workloads_cover_expected_patterns(self) -> None:
        names = {workload.name for workload in standard_workloads()}
        self.assertEqual(names, {"steady", "step", "bursty", "sinusoidal"})


class ControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.snapshot = ControlSnapshot(
            now_ms=500.0,
            queue_length=64,
            queue_growth=20,
            oldest_wait_ms=10.0,
            recent_p95_latency_ms=50.0,
            cpu_utilization=0.50,
            memory_bytes=1000,
            memory_budget_bytes=10000,
        )

    def test_latency_controller_reduces_batch_when_latency_is_high(self) -> None:
        controller = LatencyOnlyController(
            AdaptiveConfig(32, 20),
            latency_target_ms=100,
        )
        updated = controller.update(
            ControlSnapshot(**{**self.snapshot.__dict__, "recent_p95_latency_ms": 150})
        )
        self.assertEqual(updated.batch_size, 24)
        self.assertEqual(updated.max_wait_ms, 18)

    def test_resource_controller_grows_batch_with_headroom_and_backlog(self) -> None:
        controller = ResourceAwareController(
            AdaptiveConfig(32, 20),
            latency_target_ms=100,
            memory_budget_bytes=10000,
        )
        updated = controller.update(self.snapshot)
        self.assertEqual(updated.batch_size, 40)

    def test_resource_controller_reduces_batch_under_memory_pressure(self) -> None:
        controller = ResourceAwareController(
            AdaptiveConfig(32, 20),
            latency_target_ms=100,
            memory_budget_bytes=10000,
        )
        snapshot = ControlSnapshot(
            **{**self.snapshot.__dict__, "memory_bytes": 8000}
        )
        updated = controller.update(snapshot)
        self.assertEqual(updated.batch_size, 24)
        self.assertEqual(updated.max_wait_ms, 18)

    def test_fixed_controller_never_changes_its_config(self) -> None:
        config = AdaptiveConfig(32, 20)
        controller = FixedController(config)
        self.assertIs(controller.update(self.snapshot), config)


class SimulationTests(unittest.TestCase):
    def test_every_generated_event_is_completed_exactly_once(self) -> None:
        workload = Workload("small", 2.0, (RateSegment(0.0, 2.0, 40.0),))
        result = run_simulation(workload, 8, fixed_factory, policy_name="fixed")
        self.assertGreater(result.generated_events, 0)
        self.assertEqual(result.generated_events, result.completed_events)

    def test_simulation_metrics_are_nonnegative_and_consistent(self) -> None:
        workload = standard_workloads()[0]
        result = run_simulation(workload, 2, fixed_factory, policy_name="fixed")
        self.assertGreater(result.throughput_per_s, 0)
        self.assertGreaterEqual(result.mean_latency_ms, 0)
        self.assertLessEqual(result.p95_latency_ms, result.max_latency_ms)
        self.assertLessEqual(result.mean_latency_ms, result.max_latency_ms)
        self.assertLessEqual(result.completed_by_stream_end, result.completed_events)
        self.assertGreaterEqual(result.modeled_cpu_utilization, 0)
        self.assertLessEqual(result.modeled_cpu_utilization, 1)
        self.assertGreaterEqual(result.deadline_violation_rate, 0)
        self.assertLessEqual(result.deadline_violation_rate, 1)

    def test_all_standard_workloads_conserve_events(self) -> None:
        for workload in standard_workloads():
            for seed in (3, 11):
                result = run_simulation(
                    workload, seed, fixed_factory, policy_name="fixed"
                )
                with self.subTest(workload=workload.name, seed=seed):
                    self.assertEqual(
                        result.generated_events, result.completed_events
                    )

    def test_batch_parameters_stay_within_controller_limits(self) -> None:
        cfg = SimulationConfig()
        controller = ResourceAwareController(
            AdaptiveConfig(120, 98),
            latency_target_ms=10,
            memory_budget_bytes=1,
            min_batch_size=cfg.min_batch_size,
            max_batch_size=cfg.max_batch_size,
            min_wait_ms=cfg.min_wait_ms,
            max_wait_ms=cfg.max_wait_ms,
        )
        for _ in range(100):
            snapshot = ControlSnapshot(
                now_ms=1000,
                queue_length=500,
                queue_growth=100,
                oldest_wait_ms=200,
                recent_p95_latency_ms=500,
                cpu_utilization=0.95,
                memory_bytes=1000,
                memory_budget_bytes=1,
            )
            controller.update(snapshot)
        self.assertGreaterEqual(controller.config.batch_size, cfg.min_batch_size)
        self.assertLessEqual(controller.config.batch_size, cfg.max_batch_size)
        self.assertGreaterEqual(controller.config.max_wait_ms, cfg.min_wait_ms)
        self.assertLessEqual(controller.config.max_wait_ms, cfg.max_wait_ms)


if __name__ == "__main__":
    unittest.main()
