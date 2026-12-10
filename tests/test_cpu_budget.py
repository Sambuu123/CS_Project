from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from streambatch import (
    AdaptiveConfig,
    CpuBudgetController,
    FixedController,
    ResourceAwareController,
    SimulationConfig,
    Workload,
    run_simulation,
    standard_workloads,
)
from streambatch.controllers import ControlSnapshot
from streambatch.realtime import EVENT_BYTES, _payload, calibrate, run_realtime
from streambatch.simulator import fixed_factory
from streambatch.workloads import RateSegment


def snapshot(**overrides: object) -> ControlSnapshot:
    values: dict[str, object] = {
        "now_ms": 500.0, "queue_length": 0, "queue_growth": 0, "oldest_wait_ms": 0.0,
        "recent_p95_latency_ms": 20.0, "cpu_utilization": 0.70, "memory_bytes": 0,
        "memory_budget_bytes": 1_000_000,
    }
    values.update(overrides)
    return ControlSnapshot(**values)  # type: ignore[arg-type]


def budget(cfg: SimulationConfig) -> CpuBudgetController:
    return CpuBudgetController(AdaptiveConfig(32, 20.0), cfg.memory_budget_bytes)


class CpuBudgetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = CpuBudgetController(AdaptiveConfig(32, 10.0), 1_000_000)

    def test_holds_inside_the_cpu_band(self) -> None:
        self.assertEqual(self.controller.update(snapshot()), AdaptiveConfig(32, 10.0))

    def test_spare_cpu_shortens_wait(self) -> None:
        self.assertEqual(self.controller.update(snapshot(cpu_utilization=0.5)).max_wait_ms, 8.0)

    def test_high_cpu_lengthens_wait(self) -> None:
        self.assertEqual(self.controller.update(snapshot(cpu_utilization=0.9)).max_wait_ms, 12.5)

    def test_backlog_and_memory_pressure_grow_batch(self) -> None:
        self.assertEqual(self.controller.update(snapshot(queue_length=32)).batch_size, 64)
        self.assertEqual(self.controller.update(snapshot(memory_bytes=750_000)).batch_size, 128)

    def test_limits_hold_under_extreme_signals(self) -> None:
        for cpu in (0.0, 1.0):
            for _ in range(60):
                config = self.controller.update(
                    snapshot(cpu_utilization=cpu, queue_length=9999, memory_bytes=9_000_000)
                )
                self.assertTrue(8 <= config.batch_size <= 128)
                self.assertTrue(2.0 <= config.max_wait_ms <= 20.0)

    def test_steady_load_converges_to_the_cpu_band(self) -> None:
        result = run_simulation(standard_workloads()[0], 7, budget)
        self.assertEqual(result.generated_events, result.completed_events)
        self.assertTrue(0.65 <= result.modeled_cpu_utilization <= 0.75)

    def test_overload_does_not_shrink_batches(self) -> None:
        overload = Workload("overload", 15.0, (RateSegment(0.0, 15.0, 2200.0),))

        def resource_aware(cfg: SimulationConfig) -> ResourceAwareController:
            return ResourceAwareController(
                AdaptiveConfig(32, 20.0), cfg.latency_target_ms, cfg.memory_budget_bytes
            )

        new = run_simulation(overload, 7, budget)
        old = run_simulation(overload, 7, resource_aware)
        self.assertEqual(new.final_batch_size, 128)
        self.assertLess(new.p95_latency_ms, old.p95_latency_ms)


class SlowdownTests(unittest.TestCase):
    def test_slowdown_raises_utilization_only_when_configured(self) -> None:
        workload = standard_workloads()[0]
        base = run_simulation(workload, 7, fixed_factory)
        slow = run_simulation(
            workload, 7, fixed_factory, replace(SimulationConfig(), slowdowns=((5000.0, 10000.0, 1.6),))
        )
        self.assertGreater(slow.modeled_cpu_utilization, base.modeled_cpu_utilization)
        self.assertEqual(slow.generated_events, slow.completed_events)


class RealtimeTests(unittest.TestCase):
    def test_calibration_returns_interleaved_samples_without_warmup(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            samples = calibrate(Path(temp), (1, 4), repeats=2)
        self.assertEqual([size for size, _ in samples], [1, 4, 1, 4])
        self.assertTrue(all(ms > 0 for _, ms in samples))

    def test_payload_has_the_declared_size(self) -> None:
        self.assertEqual({len(_payload(i)) for i in (0, 7, 12345)}, {EVENT_BYTES})

    def test_every_event_is_stored_once(self) -> None:
        workload = Workload("short", 0.5, (RateSegment(0.0, 0.5, 200.0),))
        with tempfile.TemporaryDirectory() as temp:
            result = run_realtime(
                workload, 7, lambda cfg: FixedController(AdaptiveConfig(16, 10.0)), Path(temp)
            )
        self.assertGreater(result.generated_events, 0)
        self.assertEqual(result.generated_events, result.completed_events)
        self.assertEqual(result.generated_events, result.stored_rows)
        self.assertGreater(result.elapsed_ms, 400.0)
        self.assertGreater(result.process_cpu_ms, 0.0)
        self.assertLessEqual(result.busy_fraction, 1.0)


if __name__ == "__main__":
    unittest.main()
