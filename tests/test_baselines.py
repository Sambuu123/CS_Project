"""Tests for the published-idea baselines (Clipper AIMD, Das fixed point)."""

from __future__ import annotations

import unittest

from streambatch import (
    AdaptiveConfig,
    ClipperAimdController,
    FixedPointIntervalController,
    Workload,
    run_simulation,
    standard_workloads,
)
from streambatch.controllers import ControlSnapshot
from streambatch.workloads import RateSegment


def snapshot(**overrides: object) -> ControlSnapshot:
    values: dict[str, object] = {
        "now_ms": 500.0, "queue_length": 0, "queue_growth": 0, "oldest_wait_ms": 0.0,
        "recent_p95_latency_ms": 20.0, "cpu_utilization": 0.5, "memory_bytes": 0,
        "memory_budget_bytes": 1_000_000,
    }
    values.update(overrides)
    return ControlSnapshot(**values)  # type: ignore[arg-type]


class ClipperAimdTests(unittest.TestCase):
    def test_additive_increase_while_within_slo(self) -> None:
        c = ClipperAimdController(AdaptiveConfig(32, 10.0), batch_slo_ms=50.0)
        self.assertEqual(c.update(snapshot(queue_length=40, service_samples=((32, 17.4),))).batch_size, 36)

    def test_multiplicative_decrease_on_slo_violation(self) -> None:
        c = ClipperAimdController(AdaptiveConfig(100, 10.0), batch_slo_ms=50.0)
        self.assertEqual(c.update(snapshot(queue_length=500, service_samples=((100, 50.1),))).batch_size, 90)

    def test_no_change_without_batches_or_backlog(self) -> None:
        c = ClipperAimdController(AdaptiveConfig(32, 10.0))
        self.assertEqual(c.update(snapshot(queue_length=100)).batch_size, 32)
        self.assertEqual(c.update(snapshot(queue_length=5, service_samples=((5, 4.4),))).batch_size, 32)

    def test_limits_and_fixed_wait(self) -> None:
        c = ClipperAimdController(AdaptiveConfig(126, 7.0), batch_slo_ms=1e9)
        self.assertEqual(c.update(snapshot(queue_length=999, service_samples=((126, 1.0),))), AdaptiveConfig(128, 7.0))
        c = ClipperAimdController(AdaptiveConfig(8, 7.0), batch_slo_ms=0.0)
        self.assertEqual(c.update(snapshot(service_samples=((8, 5.0),))).batch_size, 8)

    def test_settles_where_batch_time_meets_slo(self) -> None:
        # h + c*b <= 30 ms  ->  b <= 58; AIMD oscillates just below that.
        workload = Workload("heavy", 10.0, (RateSegment(0.0, 10.0, 2000.0),))
        trace: list[dict[str, object]] = []
        run_simulation(workload, 3, lambda cfg: ClipperAimdController(AdaptiveConfig(32, 10.0), batch_slo_ms=30.0),
                       controller_trace=trace)
        late = [int(t["target_batch_size"]) for t in trace[len(trace) // 2:]]
        self.assertTrue(all(48 <= b <= 62 for b in late), late[:10])


class FixedPointIntervalTests(unittest.TestCase):
    def test_interval_is_mean_service_over_rho(self) -> None:
        c = FixedPointIntervalController(AdaptiveConfig(128, 20.0), rho=0.8)
        self.assertAlmostEqual(c.update(snapshot(service_samples=((10, 6.0), (20, 10.0)))).max_wait_ms, 10.0)

    def test_keeps_interval_without_samples_and_respects_limits(self) -> None:
        c = FixedPointIntervalController(AdaptiveConfig(128, 20.0), rho=0.8, max_wait_ms=30.0)
        self.assertEqual(c.update(snapshot()).max_wait_ms, 20.0)
        self.assertEqual(c.update(snapshot(service_samples=((128, 100.0),))).max_wait_ms, 30.0)
        self.assertEqual(c.update(snapshot(service_samples=((1, 0.1),))).max_wait_ms, 2.0)

    def test_converges_to_analytic_fixed_point(self) -> None:
        # W = (h + c*(1 + lambda*W)) / rho  ->  W = (h + c) / (rho - c*lambda)
        rate, rho, h, c = 0.5, 0.8, 2.0, 0.48
        workload = Workload("steady", 10.0, (RateSegment(0.0, 10.0, rate * 1000),))
        result = run_simulation(workload, 3, lambda cfg: FixedPointIntervalController(AdaptiveConfig(128, 20.0), rho=rho))
        self.assertAlmostEqual(result.final_max_wait_ms, (h + c) / (rho - c * rate), delta=0.6)

    def test_baselines_conserve_events(self) -> None:
        for workload in standard_workloads():
            for factory in (lambda cfg: ClipperAimdController(AdaptiveConfig(32, 10.0)),
                            lambda cfg: FixedPointIntervalController(AdaptiveConfig(128, 20.0))):
                result = run_simulation(workload, 7, factory)
                self.assertEqual(result.generated_events, result.completed_events)


if __name__ == "__main__":
    unittest.main()
