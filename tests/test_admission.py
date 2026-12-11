"""Admission control, service-time disturbances and the recorded trace."""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from streambatch import (
    AdaptiveConfig, AdmitAll, DropExpired, EarlyDrop, FixedController, GuardedAdmission, PredictiveAdmission,
    QueueCap, SimulationConfig, Workload, run_simulation, standard_workloads, trace_workload,
)
from streambatch.controllers import ControlSnapshot
from streambatch.realtime import run_realtime
from streambatch.workloads import RateSegment

ROOT = Path(__file__).resolve().parents[1]
BURST = next(w for w in standard_workloads() if w.name == "bursty")
OVERLOAD = Workload("overload", 4.0, (RateSegment(0.0, 4.0, 3000.0),))


def fixed(cfg: SimulationConfig) -> FixedController:
    return FixedController(AdaptiveConfig(128, 5.0))


def snapshot(samples, arrivals=100) -> ControlSnapshot:
    return ControlSnapshot(now_ms=100.0, queue_length=0, queue_growth=0, oldest_wait_ms=0.0, recent_p95_latency_ms=0.0,
                           cpu_utilization=0.5, memory_bytes=0, memory_budget_bytes=1, arrivals=arrivals,
                           interval_ms=100.0, service_samples=samples)


class SimulatorTests(unittest.TestCase):
    def test_default_and_admit_all_are_identical(self) -> None:
        self.assertEqual(run_simulation(BURST, 5, fixed), run_simulation(BURST, 5, fixed, admission=AdmitAll()))

    def test_no_rejections_without_overload(self) -> None:
        steady = next(w for w in standard_workloads() if w.name == "steady")
        for gate in (EarlyDrop(250.0), PredictiveAdmission(250.0), GuardedAdmission(250.0)):
            result = run_simulation(steady, 5, fixed, admission=gate)
            self.assertEqual(result.generated_events, result.completed_events)

    def test_guarded_admission_meets_the_target_under_overload(self) -> None:
        plain = run_simulation(OVERLOAD, 5, fixed)
        gated = run_simulation(OVERLOAD, 5, fixed, admission=GuardedAdmission(250.0))
        self.assertGreater(plain.deadline_violation_rate, 0.5)
        self.assertLess(gated.p95_latency_ms, 250.0)
        on_time = gated.completed_events * (1 - gated.deadline_violation_rate) / gated.generated_events
        # cannot beat capacity (about 2018 of 3000 events/s); must come close to it
        self.assertGreater(on_time, 0.6)
        self.assertLess(gated.completed_events, gated.generated_events)

    def test_queue_cap_bounds_the_queue(self) -> None:
        result = run_simulation(OVERLOAD, 5, fixed, admission=QueueCap(40))
        self.assertLessEqual(result.peak_queue_length, 40)

    def test_wrong_prior_is_corrected_online(self) -> None:
        cfg = SimulationConfig(per_event_service_ms=0.96)
        right = run_simulation(OVERLOAD, 5, fixed, cfg, admission=GuardedAdmission(250.0, prior_c_ms=0.96))
        wrong = run_simulation(OVERLOAD, 5, fixed, cfg, admission=GuardedAdmission(250.0, prior_c_ms=0.48))
        self.assertAlmostEqual(right.completed_events / wrong.completed_events, 1.0, delta=0.1)

    def test_everything_expired_leaves_an_empty_queue(self) -> None:
        result = run_simulation(OVERLOAD, 5, fixed, admission=DropExpired(1.0))
        self.assertLess(result.completed_events, result.generated_events)

    def test_noise_is_seeded_and_off_by_default(self) -> None:
        cfg = replace(SimulationConfig(), service_noise_sigma=0.3, stall_probability=0.01)
        self.assertEqual(run_simulation(BURST, 5, fixed, cfg), run_simulation(BURST, 5, fixed, cfg))
        self.assertNotEqual(run_simulation(BURST, 5, fixed, cfg), run_simulation(BURST, 5, fixed))


class PredictionTests(unittest.TestCase):
    def test_prediction_by_hand(self) -> None:
        gate = PredictiveAdmission(250.0, prior_h_ms=2.0, prior_c_ms=0.5)
        # 2 full batches of 10 ahead (7 ms each), own batch at least 4 events, 3 ms left of the running one
        self.assertAlmostEqual(gate.predicted_latency_ms(23, 10, 5.0, 3.0, 1.0), 1 + 3 + 14 + 2 + 0.5 * 4)
        # empty queue: waits for the timeout, alone in its batch
        self.assertAlmostEqual(gate.predicted_latency_ms(0, 10, 5.0, 0.0, 0.0), 5 + 2 + 0.5)

    def test_prediction_grows_with_queue_and_follows_observed_cost(self) -> None:
        gate = PredictiveAdmission(250.0)
        values = [gate.predicted_latency_ms(n, 128, 5.0, 0.0, 0.0) for n in range(0, 600, 20)]
        self.assertEqual(values, sorted(values))
        before = values[-1]
        gate.observe(snapshot(tuple((b, 4.0 + 0.96 * b) for b in (10, 20, 40))))
        self.assertGreater(gate.predicted_latency_ms(580, 128, 5.0, 0.0, 0.0), 1.8 * before)

    def test_admit_threshold_and_early_drop(self) -> None:
        gate = GuardedAdmission(100.0, margin=1.0, prior_h_ms=2.0, prior_c_ms=0.5)
        self.assertTrue(gate.admit(0, 10, 5.0, 0.0, 0.0))
        self.assertFalse(gate.admit(0, 10, 5.0, 0.0, 93.0))
        self.assertFalse(gate.expired(90.0, 10))
        self.assertTrue(gate.expired(94.0, 10))

    def test_invalid_margin(self) -> None:
        for margin in (0.0, 1.1):
            with self.assertRaises(ValueError):
                EarlyDrop(250.0, margin=margin)


class TraceTests(unittest.TestCase):
    PATH = ROOT / "data" / "nasa_jul1995_per_minute.csv"

    def test_shape_mean_and_errors(self) -> None:
        workload = trace_workload(self.PATH, 13, capacity=2000.0, mean_load=0.5)
        self.assertEqual(len(workload.segments), 1440)
        total = sum((s.end_s - s.start_s) * s.rate_per_s for s in workload.segments)
        self.assertAlmostEqual(total / workload.duration_s, 1000.0)
        self.assertGreater(max(s.rate_per_s for s in workload.segments), 2000.0)
        with self.assertRaises(ValueError):
            trace_workload(self.PATH, 99, capacity=2000.0)


class RealtimeTests(unittest.TestCase):
    def test_rejected_events_are_not_stored(self) -> None:
        burst = Workload("tiny", 0.4, (RateSegment(0.0, 0.4, 5000.0),))
        with tempfile.TemporaryDirectory() as temp:
            for gate in (QueueCap(20), DropExpired(5.0), GuardedAdmission(60.0)):
                result = run_realtime(burst, 5, fixed, Path(temp), admission=gate)
                self.assertLess(result.completed_events, result.generated_events)
                self.assertEqual(result.completed_events, result.stored_rows)


if __name__ == "__main__":
    unittest.main()
