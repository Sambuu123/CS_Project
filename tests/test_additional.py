"""Additional checks: metric definitions, edge cases, and analytic cases."""

from __future__ import annotations

import unittest
from dataclasses import replace

from streambatch import (
    AdaptiveConfig,
    CpuBudgetController,
    FixedController,
    LatencyOnlyController,
    ResourceAwareController,
    SimulationConfig,
    Workload,
    run_simulation,
    standard_workloads,
)
from streambatch.controllers import ControlSnapshot
from streambatch.simulator import BatchGenerator, FIFOEventQueue, _Event, _percentile
from streambatch.workloads import RateSegment


def snapshot(**overrides: object) -> ControlSnapshot:
    values: dict[str, object] = {
        "now_ms": 500.0, "queue_length": 0, "queue_growth": 0, "oldest_wait_ms": 0.0,
        "recent_p95_latency_ms": 20.0, "cpu_utilization": 0.50, "memory_bytes": 0,
        "memory_budget_bytes": 1_000_000,
    }
    values.update(overrides)
    return ControlSnapshot(**values)  # type: ignore[arg-type]


def fixed(batch: int, wait: float):
    return lambda cfg: FixedController(AdaptiveConfig(batch, wait))


class _ListWorkload:
    """Workload stand-in with hand-picked arrival times for analytic checks."""

    def __init__(self, name: str, duration_s: float, times_ms: list[float]) -> None:
        self.name = name
        self.duration_s = duration_s
        self._times = list(times_ms)

    def arrivals_ms(self, seed: int) -> list[float]:
        return list(self._times)


class PercentileTests(unittest.TestCase):
    def test_empty_list_gives_zero(self) -> None:
        self.assertEqual(_percentile([], 0.95), 0.0)

    def test_nearest_rank_definition(self) -> None:
        values = [float(v) for v in range(1, 101)]
        self.assertEqual(_percentile(values, 0.95), 95.0)
        self.assertEqual(_percentile(values, 0.50), 50.0)
        self.assertEqual(_percentile(values, 1.0), 100.0)

    def test_order_of_input_does_not_matter(self) -> None:
        self.assertEqual(_percentile([5.0, 1.0, 3.0], 0.95), _percentile([1.0, 3.0, 5.0], 0.95))

    def test_single_value(self) -> None:
        self.assertEqual(_percentile([42.0], 0.95), 42.0)


class WorkloadTests(unittest.TestCase):
    def test_zero_rate_segment_produces_no_events(self) -> None:
        workload = Workload("idle", 1.0, (RateSegment(0.0, 1.0, 0.0),))
        self.assertEqual(workload.arrivals_ms(1), [])

    def test_arrivals_stay_inside_their_segments(self) -> None:
        workload = Workload("gap", 3.0, (RateSegment(0.0, 1.0, 300.0), RateSegment(2.0, 3.0, 300.0)))
        arrivals = workload.arrivals_ms(3)
        self.assertTrue(arrivals)
        self.assertFalse([t for t in arrivals if 1000.0 <= t < 2000.0])
        self.assertTrue(all(0.0 <= t < 3000.0 for t in arrivals))

    def test_different_seeds_give_different_streams(self) -> None:
        workload = standard_workloads()[0]
        self.assertNotEqual(workload.arrivals_ms(1), workload.arrivals_ms(2))

    def test_event_count_matches_rate(self) -> None:
        workload = Workload("steady", 10.0, (RateSegment(0.0, 10.0, 1000.0),))
        count = len(workload.arrivals_ms(11))
        self.assertAlmostEqual(count, 10_000, delta=400)  # about 4 standard deviations

    def test_duration_parameter_scales_workloads(self) -> None:
        for workload in standard_workloads(duration_s=4.0):
            self.assertEqual(workload.duration_s, 4.0)
            self.assertTrue(all(t < 4000.0 for t in workload.arrivals_ms(5)))


class BatchGeneratorEdgeTests(unittest.TestCase):
    def test_empty_queue_is_never_ready(self) -> None:
        self.assertFalse(BatchGenerator.ready(FIFOEventQueue(), 1e9, AdaptiveConfig(1, 0.0)))

    def test_take_larger_than_queue_returns_all(self) -> None:
        queue = FIFOEventQueue(_Event(i, float(i)) for i in range(3))
        self.assertEqual(len(BatchGenerator.take(queue, 10)), 3)
        self.assertFalse(queue)

    def test_timeout_boundary_is_inclusive(self) -> None:
        queue = FIFOEventQueue([_Event(0, 100.0)])
        config = AdaptiveConfig(64, 20.0)
        self.assertFalse(BatchGenerator.ready(queue, 119.9, config))
        self.assertTrue(BatchGenerator.ready(queue, 120.0, config))


class AnalyticSimulationTests(unittest.TestCase):
    """Cases small enough to compute the expected answer by hand."""

    def test_single_event_latency_is_wait_plus_service(self) -> None:
        cfg = SimulationConfig()
        workload = _ListWorkload("one", 1.0, [100.0])
        result = run_simulation(workload, 0, fixed(32, 20.0), cfg)
        expected = 20.0 + cfg.batch_overhead_ms + cfg.per_event_service_ms
        self.assertAlmostEqual(result.p95_latency_ms, expected, places=6)
        self.assertEqual(result.batches, 1)

    def test_full_batch_is_sent_without_waiting(self) -> None:
        cfg = SimulationConfig()
        workload = _ListWorkload("burst", 1.0, [100.0] * 4)
        result = run_simulation(workload, 0, fixed(4, 50.0), cfg)
        expected = cfg.batch_overhead_ms + 4 * cfg.per_event_service_ms
        self.assertAlmostEqual(result.max_latency_ms, expected, places=6)
        self.assertEqual(result.batches, 1)
        self.assertEqual(result.mean_batch_size, 4.0)

    def test_batch_size_one_sends_each_event_alone(self) -> None:
        workload = _ListWorkload("spaced", 1.0, [10.0, 50.0, 90.0])
        result = run_simulation(workload, 0, fixed(1, 100.0))
        self.assertEqual(result.batches, 3)
        self.assertEqual(result.peak_queue_length, 1)

    def test_empty_workload_yields_zero_metrics(self) -> None:
        result = run_simulation(_ListWorkload("none", 1.0, []), 0, fixed(8, 10.0))
        self.assertEqual(result.completed_events, 0)
        self.assertEqual(result.batches, 0)
        self.assertEqual(result.p95_latency_ms, 0.0)
        self.assertEqual(result.deadline_violation_rate, 0.0)

    def test_deadline_violation_counts_late_events(self) -> None:
        cfg = replace(SimulationConfig(), latency_target_ms=10.0)
        workload = _ListWorkload("late", 1.0, [100.0, 500.0])
        result = run_simulation(workload, 0, fixed(32, 20.0), cfg)
        self.assertEqual(result.deadline_violation_rate, 1.0)

    def test_peak_memory_matches_bytes_per_event(self) -> None:
        cfg = SimulationConfig()
        workload = _ListWorkload("five", 1.0, [100.0] * 5)
        result = run_simulation(workload, 0, fixed(8, 20.0), cfg)
        self.assertEqual(result.peak_modeled_memory_bytes, 5 * cfg.bytes_per_event)


class _ShrinkWait:
    """Controller that cuts the wait from 100 ms to 2 ms at its first update."""

    def __init__(self) -> None:
        self.config = AdaptiveConfig(64, 100.0)

    def update(self, snapshot: ControlSnapshot) -> AdaptiveConfig:
        self.config = AdaptiveConfig(64, 2.0)
        return self.config


class SimulationPropertyTests(unittest.TestCase):
    def test_overdue_timeout_after_update_flushes_immediately(self) -> None:
        # Event at 50 ms; the 100 ms monitor tick lowers the wait to 2 ms, so
        # the timeout (52 ms) is already overdue and the batch leaves at 100 ms.
        cfg = SimulationConfig()
        result = run_simulation(_ListWorkload("one", 1.0, [50.0]), 0, lambda c: _ShrinkWait(), cfg)
        expected = 50.0 + cfg.batch_overhead_ms + cfg.per_event_service_ms
        self.assertAlmostEqual(result.max_latency_ms, expected, places=6)

    def test_longer_wait_lowers_cpu_at_light_load(self) -> None:
        workload = Workload("light", 5.0, (RateSegment(0.0, 5.0, 300.0),))
        short = run_simulation(workload, 4, fixed(128, 2.0))
        long = run_simulation(workload, 4, fixed(128, 30.0))
        self.assertLess(long.modeled_cpu_utilization, short.modeled_cpu_utilization)
        self.assertGreater(long.mean_batch_size, short.mean_batch_size)
        self.assertGreater(long.p95_latency_ms, short.p95_latency_ms)

    def test_overload_with_small_batches_builds_a_backlog(self) -> None:
        workload = Workload("heavy", 3.0, (RateSegment(0.0, 3.0, 1900.0),))
        small = run_simulation(workload, 4, fixed(8, 20.0))
        large = run_simulation(workload, 4, fixed(128, 20.0))
        self.assertGreater(small.p95_latency_ms, large.p95_latency_ms)
        self.assertGreater(small.peak_queue_length, large.peak_queue_length)

    def test_latency_ordering_mean_p95_max(self) -> None:
        for workload in standard_workloads():
            result = run_simulation(workload, 9, fixed(32, 20.0))
            self.assertLessEqual(result.mean_latency_ms, result.max_latency_ms)
            self.assertLessEqual(result.p95_latency_ms, result.max_latency_ms)
            self.assertLessEqual(result.completed_by_stream_end, result.completed_events)

    def test_controller_trace_records_every_monitor_tick(self) -> None:
        cfg = SimulationConfig()
        workload = standard_workloads(duration_s=3.0)[2]
        trace: list[dict[str, object]] = []
        run_simulation(
            workload, 7,
            lambda c: CpuBudgetController(AdaptiveConfig(32, 20.0), c.memory_budget_bytes),
            cfg, controller_trace=trace,
        )
        self.assertGreaterEqual(len(trace), int(3000 / cfg.monitor_interval_ms) - 1)
        times = [entry["time_ms"] for entry in trace]
        self.assertEqual(times, sorted(times))
        for entry in trace:
            self.assertTrue(0.0 <= entry["simulated_cpu_utilization"] <= 1.0)
            self.assertTrue(8 <= entry["target_batch_size"] <= 128)


class ControllerEdgeTests(unittest.TestCase):
    def test_latency_controller_does_not_grow_without_backlog(self) -> None:
        controller = LatencyOnlyController(AdaptiveConfig(32, 20.0), latency_target_ms=250.0)
        config = controller.update(snapshot(recent_p95_latency_ms=10.0, queue_length=5))
        self.assertEqual(config.batch_size, 32)

    def test_latency_controller_holds_inside_hysteresis_band(self) -> None:
        controller = LatencyOnlyController(AdaptiveConfig(32, 20.0), latency_target_ms=250.0)
        config = controller.update(snapshot(recent_p95_latency_ms=200.0, queue_length=500))
        self.assertEqual(config, AdaptiveConfig(32, 20.0))

    def test_resource_controller_holds_when_queue_shrinks(self) -> None:
        controller = ResourceAwareController(AdaptiveConfig(32, 20.0), 250.0, 1_000_000)
        config = controller.update(snapshot(queue_growth=-5, queue_length=10))
        self.assertEqual(config, AdaptiveConfig(32, 20.0))

    def test_resource_controller_zero_budget_does_not_crash(self) -> None:
        controller = ResourceAwareController(AdaptiveConfig(32, 20.0), 250.0, 0)
        config = controller.update(snapshot(memory_bytes=0, memory_budget_bytes=0))
        self.assertGreaterEqual(config.batch_size, 8)

    def test_cpu_budget_batch_doubles_and_caps(self) -> None:
        controller = CpuBudgetController(AdaptiveConfig(48, 10.0), 1_000_000)
        self.assertEqual(controller.update(snapshot(queue_length=100)).batch_size, 96)
        self.assertEqual(controller.update(snapshot(queue_length=200)).batch_size, 128)

    def test_cpu_budget_wait_converges_to_bounds(self) -> None:
        controller = CpuBudgetController(AdaptiveConfig(32, 10.0), 1_000_000)
        for _ in range(50):
            controller.update(snapshot(cpu_utilization=0.99))
        self.assertEqual(controller.config.max_wait_ms, 20.0)
        for _ in range(50):
            controller.update(snapshot(cpu_utilization=0.0))
        self.assertEqual(controller.config.max_wait_ms, 2.0)


if __name__ == "__main__":
    unittest.main()
