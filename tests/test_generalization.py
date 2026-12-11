"""Held-out workloads, capacity helper and the stored generalization study."""

from __future__ import annotations

import csv
import sys
import unittest
from pathlib import Path

from streambatch import capacity_per_s, heldout_workloads, run_simulation, standard_workloads

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments"))
from common import factory  # noqa: E402


class HeldoutWorkloadTests(unittest.TestCase):
    def test_capacity_formula(self) -> None:
        self.assertAlmostEqual(capacity_per_s(2.0, 0.48), 128_000 / 63.44)
        self.assertAlmostEqual(capacity_per_s(1.0, 1.0, batch_size=1), 500.0)

    def test_shapes_are_new_contiguous_and_scaled(self) -> None:
        capacity = capacity_per_s(2.0, 0.48)
        workloads = heldout_workloads(capacity)
        names = {w.name for w in workloads}
        self.assertEqual(names, {"ramp", "onoff", "flash", "diurnal"})
        self.assertFalse(names & {w.name for w in standard_workloads()})
        for workload in workloads:
            self.assertAlmostEqual(workload.segments[0].start_s, 0.0)
            self.assertAlmostEqual(workload.segments[-1].end_s, 15.0)
            for left, right in zip(workload.segments, workload.segments[1:]):
                self.assertAlmostEqual(left.end_s, right.start_s)
            self.assertTrue(all(0 < s.rate_per_s <= 1.3 * capacity for s in workload.segments))
        flash = workloads[2]
        self.assertAlmostEqual(max(s.rate_per_s for s in flash.segments), 1.2 * capacity)

    def test_shape_is_fixed_by_shape_seed_and_scales_linearly(self) -> None:
        a, b = heldout_workloads(1000.0), heldout_workloads(1000.0)
        self.assertEqual(a, b)
        doubled = heldout_workloads(2000.0)
        for x, y in zip(a, doubled):
            self.assertEqual([s.end_s for s in x.segments], [s.end_s for s in y.segments])
            for s, t in zip(x.segments, y.segments):
                self.assertAlmostEqual(2 * s.rate_per_s, t.rate_per_s)
        self.assertNotEqual(heldout_workloads(1000.0, shape_seed=1)[1], a[1])


class RaOptPriorTests(unittest.TestCase):
    def test_prior_override_is_used_and_default_follows_config(self) -> None:
        from streambatch import SimulationConfig

        cfg = SimulationConfig(batch_overhead_ms=6.0, per_event_service_ms=0.4)
        default = factory({"kind": "ra_opt"})(cfg)
        wrong = factory({"kind": "ra_opt", "prior_h_ms": 2.0, "prior_c_ms": 0.48})(cfg)
        self.assertEqual((default.model.h_ms, default.model.c_ms), (6.0, 0.4))
        self.assertEqual((wrong.model.h_ms, wrong.model.c_ms), (2.0, 0.48))


class GeneralizationResultTests(unittest.TestCase):
    @staticmethod
    def rows(name: str) -> list[dict[str, str]]:
        with (ROOT / "results" / "generalization" / name).open(encoding="utf-8") as file:
            return list(csv.DictReader(file))

    def test_ra_opt_has_lowest_mean_and_worst_case_regret(self) -> None:
        overall = {r["policy"]: r for r in self.rows("overall.csv")}
        ra = overall.pop("ra_opt")
        self.assertLess(float(ra["mean_regret"]), 0.01)
        self.assertLess(float(ra["max_regret"]), 0.07)
        for other in overall.values():
            self.assertGreater(float(other["mean_regret"]), 3 * float(ra["mean_regret"]))
            self.assertGreater(float(other["max_regret"]), float(ra["max_regret"]))

    def test_stored_run_is_reproduced(self) -> None:
        from dataclasses import replace

        from streambatch import SimulationConfig

        row = next(r for r in self.rows("raw_runs.csv")
                   if r["policy"] == "ra_opt" and r["cost"] == "io_heavy" and r["workload"] == "onoff")
        workload = heldout_workloads(capacity_per_s(6.0, 0.40))[1]
        cfg = replace(SimulationConfig(), batch_overhead_ms=6.0, per_event_service_ms=0.40)
        spec = {"kind": "ra_opt", "cpu_weight": 20.0, "prior_h_ms": 2.0, "prior_c_ms": 0.48}
        fresh = run_simulation(workload, int(row["seed"]), factory(spec), config=cfg)
        self.assertAlmostEqual(fresh.p95_latency_ms, float(row["p95_latency_ms"]), places=9)


if __name__ == "__main__":
    unittest.main()


class ConfirmBatchCapResultTests(unittest.TestCase):
    def test_preregistered_criteria_hold(self) -> None:
        with (ROOT / "results" / "confirm_batchcap" / "summary.csv").open(encoding="utf-8") as file:
            cells = list(csv.DictReader(file))
        self.assertEqual(len(cells), 20)
        self.assertLess(sum(float(c["j_change"]) for c in cells) / len(cells), 0)
        for c in cells:  # no cell worse by > 0.5% with the CI above zero
            self.assertFalse(float(c["j_change"]) > 0.005 and float(c["ci_low"]) > 0)
        with (ROOT / "results" / "confirm_batchcap" / "verdict.csv").open(encoding="utf-8") as file:
            self.assertEqual(next(csv.DictReader(file))["accepted"], "True")
