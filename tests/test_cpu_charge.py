"""RA-Opt charging only the CPU part of the batch cost (charge="cpu")."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from streambatch import (
    AdaptiveConfig, OptimalWaitController, SimulationConfig, Workload, run_simulation, standard_workloads,
)
from streambatch.controllers import ControlSnapshot, optimal_wait_ms
from streambatch.realtime import calibrate, run_realtime
from streambatch.workloads import RateSegment


def snapshot(service, cpu, arrivals=90, interval=100.0) -> ControlSnapshot:
    return ControlSnapshot(now_ms=100.0, queue_length=0, queue_growth=0, oldest_wait_ms=0.0,
                           recent_p95_latency_ms=0.0, cpu_utilization=0.5, memory_bytes=0,
                           memory_budget_bytes=1_000_000, arrivals=arrivals, interval_ms=interval,
                           service_samples=service, cpu_samples=cpu)


def controller(charge: str) -> OptimalWaitController:
    return OptimalWaitController(AdaptiveConfig(128, 20.0), memory_budget_bytes=1_000_000, charge=charge)


SIZES = (8, 16, 32, 64)
SERVICE = tuple((b, 3.0 + 0.5 * b) for b in SIZES)   # h = 3.0, c = 0.5
CPU = tuple((b, 0.3 + 0.45 * b) for b in SIZES)      # h_cpu = 0.3


class CpuChargeTests(unittest.TestCase):
    def test_unknown_charge_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            controller("disk")

    def test_cpu_charge_fits_cpu_overhead_and_waits_less(self) -> None:
        service, cpu = controller("service"), controller("cpu")
        for _ in range(3):
            w_service = service.update(snapshot(SERVICE, CPU)).max_wait_ms
            w_cpu = cpu.update(snapshot(SERVICE, CPU)).max_wait_ms
        self.assertAlmostEqual(cpu.charged_h_ms, 0.3, places=6)
        self.assertAlmostEqual(service.charged_h_ms, 3.0, places=6)
        self.assertAlmostEqual(cpu.model.c_ms, 0.5, places=6)  # latency still uses the full service time
        self.assertAlmostEqual(w_service, optimal_wait_ms(0.9, 3.0, 0.5, 20.0), places=6)
        self.assertAlmostEqual(w_cpu, max(2.0, optimal_wait_ms(0.9, 0.3, 0.5, 20.0)), places=6)
        self.assertLess(w_cpu, w_service)

    def test_service_charge_ignores_cpu_samples(self) -> None:
        a, b = controller("service"), controller("service")
        for _ in range(3):
            self.assertEqual(a.update(snapshot(SERVICE, CPU)), b.update(snapshot(SERVICE, ())))

    def test_simulator_treats_all_service_as_cpu(self) -> None:
        for workload in standard_workloads()[:2]:
            results = [run_simulation(workload, 5, lambda cfg, ch=ch: OptimalWaitController(
                AdaptiveConfig(32, 20.0), memory_budget_bytes=cfg.memory_budget_bytes, charge=ch))
                for ch in ("service", "cpu")]
            self.assertEqual(results[0].p95_latency_ms, results[1].p95_latency_ms)
            self.assertEqual(results[0].final_max_wait_ms, results[1].final_max_wait_ms)


class _Recorder:
    def __init__(self) -> None:
        self.config = AdaptiveConfig(16, 5.0)
        self.cpu: list[tuple[int, float]] = []
        self.service: list[tuple[int, float]] = []

    def update(self, snap: ControlSnapshot) -> AdaptiveConfig:
        self.cpu += snap.cpu_samples
        self.service += snap.service_samples
        return self.config


class RealtimeCpuSampleTests(unittest.TestCase):
    def test_realtime_reports_cpu_per_batch(self) -> None:
        recorder = _Recorder()
        workload = Workload("tiny", 0.6, (RateSegment(0.0, 0.6, 300.0),))
        with tempfile.TemporaryDirectory(dir=Path.cwd(), prefix=".test_") as temp:
            run_realtime(workload, 1, lambda cfg: recorder, Path(temp), SimulationConfig())
        self.assertTrue(recorder.cpu)
        self.assertEqual([b for b, _ in recorder.cpu], [b for b, _ in recorder.service])
        self.assertTrue(all(cpu >= 0 for _, cpu in recorder.cpu))

    def test_calibrate_returns_cpu_samples(self) -> None:
        cpu: list[tuple[int, float]] = []
        with tempfile.TemporaryDirectory(dir=Path.cwd(), prefix=".test_") as temp:
            service = calibrate(Path(temp), (1, 4), 2, cpu)
        self.assertEqual([b for b, _ in cpu], [b for b, _ in service])
        self.assertEqual(len(cpu), 4)


if __name__ == "__main__":
    unittest.main()
