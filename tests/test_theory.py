"""Check the simulator against closed-form results from the analytic model.

Service time of a batch of size b is h + c*b (h = batch overhead, c = per-event
cost). This gives three results that the simulator must reproduce:

* capacity:     mu(b) = b / (h + c*b) events/ms, increasing in b;
* stability:    a constant rate below mu(b_max) keeps the queue bounded, a rate
                above it grows the queue by about (lambda - mu) per ms;
* utilization:  u(W) = lambda*c + lambda*h / (1 + lambda*W) for a timeout-driven
                fixed policy at light load (W = max wait).
"""

from __future__ import annotations

import statistics
import unittest

from streambatch import AdaptiveConfig, FixedController, SimulationConfig, Workload, run_simulation
from streambatch.workloads import RateSegment

CFG = SimulationConfig()
H = CFG.batch_overhead_ms
C = CFG.per_event_service_ms


def capacity_per_s(batch: int) -> float:
    return 1000.0 * batch / (H + C * batch)


def predicted_utilization(rate_per_s: float, wait_ms: float) -> float:
    lam = rate_per_s / 1000.0
    return lam * C + lam * H / (1 + lam * wait_ms)


def constant(rate: float, duration_s: float) -> Workload:
    return Workload(f"rate_{rate:g}", duration_s, (RateSegment(0.0, duration_s, rate),))


def fixed(batch: int, wait: float):
    return lambda cfg: FixedController(AdaptiveConfig(batch, wait))


class _Periodic:
    """Deterministic arrivals every ``gap_ms``; used for exact checks."""

    def __init__(self, count: int, gap_ms: float) -> None:
        self.name = "periodic"
        self.duration_s = count * gap_ms / 1000.0
        self._times = [gap_ms * (i + 1) for i in range(count)]

    def arrivals_ms(self, seed: int) -> list[float]:
        return list(self._times)


class CapacityTests(unittest.TestCase):
    def test_capacity_increases_with_batch_size(self) -> None:
        sizes = (1, 8, 32, 64, 128)
        capacities = [capacity_per_s(b) for b in sizes]
        self.assertEqual(capacities, sorted(capacities))
        self.assertLess(capacities[-1], 1000.0 / C)  # bounded by 1/c

    def test_rate_below_capacity_keeps_queue_bounded(self) -> None:
        rate = 0.8 * capacity_per_s(128)
        result = run_simulation(constant(rate, 10.0), 3, fixed(128, 20.0))
        self.assertLess(result.peak_queue_length, 2 * 128)
        self.assertLess(result.p95_latency_ms, 100.0)

    def test_rate_above_capacity_grows_queue_at_predicted_slope(self) -> None:
        duration_s, rate = 10.0, 2500.0
        mu = capacity_per_s(128)
        self.assertGreater(rate, mu)
        result = run_simulation(constant(rate, duration_s), 3, fixed(128, 20.0))
        predicted_backlog = (rate - mu) * duration_s
        self.assertAlmostEqual(result.peak_queue_length / predicted_backlog, 1.0, delta=0.05)

    def test_small_batch_saturates_where_large_batch_does_not(self) -> None:
        rate = 1500.0
        self.assertGreater(rate, capacity_per_s(8))
        self.assertLess(rate, capacity_per_s(128))
        small = run_simulation(constant(rate, 5.0), 3, fixed(8, 20.0))
        large = run_simulation(constant(rate, 5.0), 3, fixed(128, 20.0))
        self.assertGreater(small.peak_queue_length, 10 * large.peak_queue_length)


class UtilizationModelTests(unittest.TestCase):
    def test_simulated_utilization_matches_closed_form(self) -> None:
        for rate in (200.0, 600.0, 1000.0):
            for wait in (5.0, 10.0, 20.0):
                with self.subTest(rate=rate, wait=wait):
                    measured = statistics.fmean(
                        run_simulation(constant(rate, 15.0), seed, fixed(128, wait))
                        .modeled_cpu_utilization
                        for seed in (101, 102, 103)
                    )
                    self.assertAlmostEqual(measured, predicted_utilization(rate, wait), delta=0.01)

    def test_longer_wait_has_diminishing_cpu_savings(self) -> None:
        rate = 600.0
        savings = [
            predicted_utilization(rate, a) - predicted_utilization(rate, b)
            for a, b in ((2, 6), (6, 10), (10, 14), (14, 18))
        ]
        self.assertEqual(savings, sorted(savings, reverse=True))


class ExactPeriodicTests(unittest.TestCase):
    def test_timeout_driven_batches_have_exact_size_and_latency(self) -> None:
        # One event per 2 ms, timeout 10 ms -> the first event triggers a flush
        # after 10 ms, when 6 events (t0 .. t0+10) are waiting.
        result = run_simulation(_Periodic(600, 2.0), 0, fixed(128, 10.0))
        self.assertAlmostEqual(result.mean_batch_size, 6.0, delta=0.05)
        expected_max = 10.0 + H + C * 6
        self.assertAlmostEqual(result.max_latency_ms, expected_max, places=6)

    def test_size_driven_batches_never_wait_for_timeout(self) -> None:
        # Batch of 4 fills in 4 ms, long before the 50 ms timeout.
        result = run_simulation(_Periodic(400, 1.0), 0, fixed(4, 50.0))
        self.assertEqual(result.batches, 100)
        self.assertLess(result.max_latency_ms, 3.0 + H + C * 4 + 1e-6)

    def test_throughput_equals_arrival_rate_when_stable(self) -> None:
        result = run_simulation(_Periodic(1000, 2.0), 0, fixed(32, 10.0))
        self.assertAlmostEqual(result.streaming_throughput_per_s, 500.0, delta=10.0)


if __name__ == "__main__":
    unittest.main()
