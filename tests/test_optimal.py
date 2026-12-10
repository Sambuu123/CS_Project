"""Tests for the cost-optimal wait (RA-Opt) and its online cost model."""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from streambatch import (
    AdaptiveConfig,
    OnlineCostModel,
    OptimalWaitController,
    SimulationConfig,
    Workload,
    optimal_wait_ms,
    run_simulation,
    standard_workloads,
)
from streambatch.controllers import ControlSnapshot
from streambatch.realtime import run_realtime
from streambatch.workloads import RateSegment

H, C = 2.0, 0.48


def snapshot(**overrides: object) -> ControlSnapshot:
    values: dict[str, object] = {
        "now_ms": 500.0, "queue_length": 0, "queue_growth": 0, "oldest_wait_ms": 0.0,
        "recent_p95_latency_ms": 20.0, "cpu_utilization": 0.5, "memory_bytes": 0,
        "memory_budget_bytes": 1_000_000,
    }
    values.update(overrides)
    return ControlSnapshot(**values)  # type: ignore[arg-type]


def model_cost(rate: float, wait: float, alpha: float) -> float:
    """Light-load mean latency + alpha * CPU per event (closed form)."""
    x = 1 + rate * wait
    latency = (wait + rate * wait * wait / 2) / x + H + C * (x + (x - 1) / x)
    return latency + alpha * (C + H / x)


def ra_opt(alpha: float):
    return lambda cfg: OptimalWaitController(
        AdaptiveConfig(32, 20.0), cfg.memory_budget_bytes, cpu_weight=alpha
    )


class OptimalWaitFormulaTests(unittest.TestCase):
    def test_formula_matches_brute_force_minimum(self) -> None:
        for rate in (0.2, 0.5, 0.9, 1.4):
            for alpha in (5.0, 20.0, 50.0):
                with self.subTest(rate=rate, alpha=alpha):
                    grid = [i / 100 for i in range(0, 10_000)]
                    best = min(grid, key=lambda w: model_cost(rate, w, alpha))
                    self.assertAlmostEqual(optimal_wait_ms(rate, H, C, alpha), best, delta=0.011)

    def test_optimum_is_a_minimum(self) -> None:
        wait = optimal_wait_ms(0.9, H, C, 20.0)
        self.assertGreater(wait, 0)
        for step in (-1.0, -0.1, 0.1, 1.0):
            self.assertGreater(model_cost(0.9, wait + step, 20.0), model_cost(0.9, wait, 20.0))

    def test_no_wait_when_cpu_is_cheap_or_no_traffic(self) -> None:
        self.assertEqual(optimal_wait_ms(0.9, H, C, 0.0), 0.0)
        self.assertEqual(optimal_wait_ms(0.0, H, C, 20.0), 0.0)
        self.assertEqual(optimal_wait_ms(0.001, H, C, 20.0), 0.0)

    def test_wait_grows_with_cpu_weight_and_shrinks_with_rate(self) -> None:
        by_alpha = [optimal_wait_ms(0.9, H, C, a) for a in (5, 10, 20, 50, 100)]
        self.assertEqual(by_alpha, sorted(by_alpha))
        by_rate = [optimal_wait_ms(r, H, C, 20.0) for r in (0.2, 0.5, 0.9, 1.4)]
        self.assertEqual(by_rate, sorted(by_rate, reverse=True))

    def test_known_value(self) -> None:
        # lambda = 0.9/ms, alpha = 50: x* = sqrt(178.136 / 1.864) = 9.776
        self.assertAlmostEqual(optimal_wait_ms(0.9, H, C, 50.0), 9.751, places=2)


class OnlineCostModelTests(unittest.TestCase):
    def test_recovers_h_and_c_from_exact_samples(self) -> None:
        model = OnlineCostModel(prior_h_ms=5.0, prior_c_ms=1.0)
        samples = tuple((b, 3.0 + 0.25 * b) for b in (4, 9, 16, 30))
        model.observe(snapshot(service_samples=samples))
        self.assertAlmostEqual(model.h_ms, 3.0, places=9)
        self.assertAlmostEqual(model.c_ms, 0.25, places=9)

    def test_keeps_priors_when_all_batches_have_one_size(self) -> None:
        model = OnlineCostModel(prior_h_ms=2.0, prior_c_ms=0.48)
        model.observe(snapshot(service_samples=((16, 10.0),) * 5))
        self.assertEqual((model.h_ms, model.c_ms), (2.0, 0.48))

    def test_rate_is_exponentially_smoothed(self) -> None:
        model = OnlineCostModel(2.0, 0.48, rate_weight=0.5)
        model.observe(snapshot(arrivals=100, interval_ms=100.0))
        self.assertAlmostEqual(model.rate_per_ms, 1.0)
        model.observe(snapshot(arrivals=0, interval_ms=100.0))
        self.assertAlmostEqual(model.rate_per_ms, 0.5)
        model.observe(snapshot(arrivals=0, interval_ms=0.0))  # empty interval ignored
        self.assertAlmostEqual(model.rate_per_ms, 0.5)

    def test_follows_a_cost_change(self) -> None:
        model = OnlineCostModel(2.0, 0.48)
        for _ in range(20):
            model.observe(snapshot(service_samples=tuple((b, 2.0 + 0.48 * b) for b in (6, 12))))
        for _ in range(200):
            model.observe(snapshot(service_samples=tuple((b, 1.6 * (2.0 + 0.48 * b)) for b in (6, 12))))
        self.assertAlmostEqual(model.h_ms, 3.2, places=2)
        self.assertAlmostEqual(model.c_ms, 0.768, places=3)


class SnapshotMeasurementTests(unittest.TestCase):
    def test_simulator_reports_every_arrival_and_exact_service_times(self) -> None:
        cfg = SimulationConfig()
        seen: list[ControlSnapshot] = []

        class Recorder:
            config = AdaptiveConfig(16, 10.0)

            def update(self, snap: ControlSnapshot) -> AdaptiveConfig:
                seen.append(snap)
                return self.config

        workload = Workload("tail", 2.0, (RateSegment(0.0, 1.9, 400.0),))
        result = run_simulation(workload, 5, lambda c: Recorder(), cfg)
        self.assertEqual(sum(s.arrivals for s in seen), result.generated_events)
        samples = [sample for s in seen for sample in s.service_samples]
        self.assertTrue(samples)
        for size, service in samples:
            self.assertAlmostEqual(service, cfg.batch_overhead_ms + size * cfg.per_event_service_ms)
        self.assertTrue(all(abs(s.interval_ms - cfg.monitor_interval_ms) < 1e-6 for s in seen[1:]))


class OptimalWaitControllerTests(unittest.TestCase):
    def test_wait_stays_within_limits(self) -> None:
        controller = OptimalWaitController(AdaptiveConfig(32, 20.0), 1_000_000, cpu_weight=1e6)
        self.assertEqual(controller.update(snapshot(arrivals=1, interval_ms=100.0)).max_wait_ms, 100.0)
        controller = OptimalWaitController(AdaptiveConfig(32, 20.0), 1_000_000, cpu_weight=0.0)
        self.assertEqual(controller.update(snapshot(arrivals=90, interval_ms=100.0)).max_wait_ms, 2.0)

    def test_holds_wait_until_the_rate_is_known(self) -> None:
        controller = OptimalWaitController(AdaptiveConfig(32, 20.0), 1_000_000)
        self.assertEqual(controller.update(snapshot()).max_wait_ms, 20.0)

    def test_settles_on_the_theoretical_wait_at_steady_load(self) -> None:
        workload = Workload("steady", 10.0, (RateSegment(0.0, 10.0, 900.0),))
        result = run_simulation(workload, 7, ra_opt(20.0))
        self.assertAlmostEqual(result.final_max_wait_ms, optimal_wait_ms(0.9, H, C, 20.0), delta=0.6)

    def test_batch_grows_with_backlog(self) -> None:
        controller = OptimalWaitController(AdaptiveConfig(32, 20.0), 1_000_000)
        self.assertEqual(controller.update(snapshot(queue_length=40)).batch_size, 64)

    def test_conserves_events_on_every_workload(self) -> None:
        for workload in standard_workloads():
            with self.subTest(workload=workload.name):
                result = run_simulation(workload, 7, ra_opt(20.0))
                self.assertEqual(result.generated_events, result.completed_events)

    def test_learns_contention_and_lengthens_wait(self) -> None:
        cfg = replace(SimulationConfig(), slowdowns=((0.0, 1e9, 1.6),))
        workload = Workload("steady", 8.0, (RateSegment(0.0, 8.0, 500.0),))
        plain = run_simulation(workload, 7, ra_opt(20.0))
        slow = run_simulation(workload, 7, ra_opt(20.0), cfg)
        self.assertGreater(slow.final_max_wait_ms, plain.final_max_wait_ms)

    def test_realtime_prototype_runs_ra_opt(self) -> None:
        workload = Workload("short", 0.5, (RateSegment(0.0, 0.5, 200.0),))
        with tempfile.TemporaryDirectory() as temp:
            result = run_realtime(workload, 7, ra_opt(20.0), Path(temp))
        self.assertEqual(result.generated_events, result.stored_rows)


if __name__ == "__main__":
    unittest.main()
