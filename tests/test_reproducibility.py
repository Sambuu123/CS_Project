"""Experiment helpers and reproduction of the numbers reported in the thesis."""

from __future__ import annotations

import csv
import statistics
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments"))

from common import (  # noqa: E402
    EVAL_SEEDS,
    DEV_SEEDS,
    POLICIES,
    bootstrap_ci,
    factory,
    group,
    make_controller,
    paired_difference,
    write_csv,
)
from streambatch import SimulationConfig, run_simulation, standard_workloads  # noqa: E402

RAW_RUNS = ROOT / "results" / "raw_runs.csv"


def load_raw_runs() -> list[dict[str, str]]:
    with RAW_RUNS.open(encoding="utf-8") as file:
        return list(csv.DictReader(file))


class StatisticsHelperTests(unittest.TestCase):
    def test_bootstrap_ci_contains_the_mean_and_is_repeatable(self) -> None:
        values = [float(v) for v in range(1, 31)]
        low, high = bootstrap_ci(values)
        self.assertLess(low, statistics.fmean(values))
        self.assertGreater(high, statistics.fmean(values))
        self.assertEqual((low, high), bootstrap_ci(values))

    def test_bootstrap_ci_of_constant_is_a_point(self) -> None:
        self.assertEqual(bootstrap_ci([4.0] * 10), (4.0, 4.0))

    def test_paired_difference_matches_rows_by_seed(self) -> None:
        first = [{"seed": 1, "x": 10.0}, {"seed": 2, "x": 20.0}]
        second = [{"seed": 2, "x": 15.0}, {"seed": 1, "x": 9.0}]
        difference, low, high = paired_difference(first, second, "x")
        self.assertAlmostEqual(difference, 3.0)
        self.assertLessEqual(low, difference)
        self.assertGreaterEqual(high, difference)

    def test_group_keeps_every_row(self) -> None:
        rows = [{"a": i % 3, "b": i} for i in range(10)]
        groups = group(rows, "a")
        self.assertEqual(sorted(groups), [(0,), (1,), (2,)])
        self.assertEqual(sum(len(v) for v in groups.values()), 10)

    def test_write_csv_round_trip(self) -> None:
        rows = [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sub" / "out.csv"
            write_csv(path, rows)
            with path.open(encoding="utf-8") as file:
                self.assertEqual(list(csv.DictReader(file)), [{"a": "1", "b": "x"}, {"a": "2", "b": "y"}])


class ExperimentSetupTests(unittest.TestCase):
    def test_evaluation_seeds_are_disjoint_from_development_seeds(self) -> None:
        self.assertFalse(set(DEV_SEEDS) & set(EVAL_SEEDS))
        self.assertEqual(len(EVAL_SEEDS), 30)

    def test_every_policy_builds_a_controller(self) -> None:
        cfg = SimulationConfig()
        for name, spec in POLICIES.items():
            with self.subTest(policy=name):
                controller = make_controller(spec, cfg)
                self.assertGreaterEqual(controller.config.batch_size, cfg.min_batch_size)

    def test_unknown_controller_kind_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            make_controller({"kind": "magic"}, SimulationConfig())

    def test_make_controller_does_not_mutate_the_spec(self) -> None:
        spec = {"kind": "fixed", "batch": 64}
        make_controller(spec, SimulationConfig())
        self.assertEqual(spec, {"kind": "fixed", "batch": 64})


class ReportedResultTests(unittest.TestCase):
    """The stored CSV must match a fresh simulation and the thesis text."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.rows = load_raw_runs()

    def test_raw_runs_cover_the_full_matrix(self) -> None:
        self.assertEqual(len(self.rows), 4 * len(POLICIES) * len(EVAL_SEEDS))
        self.assertTrue(all(r["generated_events"] == r["completed_events"] for r in self.rows))

    def test_stored_runs_are_reproduced_exactly(self) -> None:
        workloads = {w.name: w for w in standard_workloads()}
        stored = {(r["workload"], r["policy"], int(r["seed"])): r for r in self.rows}
        sample = [
            (workload, policy, seed)
            for workload in ("steady", "bursty")
            for policy in ("latency_only", "cpu_budget", "fixed_128")
            for seed in EVAL_SEEDS[:3]
        ]
        for key in sample:
            workload, policy, seed = key
            with self.subTest(run=key):
                fresh = run_simulation(workloads[workload], seed, factory(POLICIES[policy]), policy_name=policy)
                row = stored[key]
                self.assertEqual(fresh.generated_events, int(row["generated_events"]))
                self.assertEqual(fresh.batches, int(row["batches"]))
                self.assertAlmostEqual(fresh.p95_latency_ms, float(row["p95_latency_ms"]), places=9)
                self.assertAlmostEqual(
                    fresh.modeled_cpu_utilization, float(row["modeled_cpu_utilization"]), places=9
                )

    def _mean_p95(self, workload: str, policy: str) -> float:
        return statistics.fmean(
            float(r["p95_latency_ms"]) for r in self.rows
            if r["workload"] == workload and r["policy"] == policy
        )

    def test_headline_bursty_improvement_is_58_9_percent(self) -> None:
        ra_cpu = self._mean_p95("bursty", "cpu_budget")
        latency = self._mean_p95("bursty", "latency_only")
        self.assertAlmostEqual(ra_cpu, 798.6, delta=0.05)
        self.assertAlmostEqual(latency, 1944.0, delta=0.05)
        self.assertAlmostEqual(100 * (1 - ra_cpu / latency), 58.9, delta=0.05)

    def test_bursty_difference_to_fixed_128_is_0_3_percent(self) -> None:
        ra_cpu = self._mean_p95("bursty", "cpu_budget")
        fixed = self._mean_p95("bursty", "fixed_128")
        self.assertAlmostEqual(100 * (1 - ra_cpu / fixed), 0.3, delta=0.05)

    def test_steady_p95_drops_from_31_9_to_14_1_ms(self) -> None:
        self.assertAlmostEqual(self._mean_p95("steady", "latency_only"), 31.9, delta=0.05)
        self.assertAlmostEqual(self._mean_p95("steady", "cpu_budget"), 14.1, delta=0.05)


class OptimalStudyResultTests(unittest.TestCase):
    """Numbers quoted in the RA-Opt chapter, read from results/optimal/."""

    @staticmethod
    def load(name: str) -> list[dict[str, str]]:
        with (ROOT / "results" / "optimal" / name).open(encoding="utf-8") as file:
            return list(csv.DictReader(file))

    def test_closed_form_wait_has_negligible_regret(self) -> None:
        rows = self.load("wstar.csv")
        self.assertEqual(len(rows), 12)
        self.assertLess(max(float(r["regret"]) for r in rows), 0.0007)

    def test_ra_opt_beats_ra_cpu_and_stays_near_best_fixed(self) -> None:
        rows = self.load("comparison.csv")
        self.assertEqual(len(rows), 12)
        for r in rows:
            with self.subTest(workload=r["workload"], alpha=r["alpha"]):
                self.assertLess(float(r["j_ra_opt"]), float(r["j_cpu_budget"]))
                self.assertLess(float(r["j_ra_opt"]) / float(r["j_best_fixed"]) - 1, 0.0125)

    def test_comparison_matches_a_fresh_run(self) -> None:
        from streambatch import standard_workloads as workloads

        runs = self.load("comparison_runs.csv")
        row = next(r for r in runs if r["workload"] == "sinusoidal" and r["policy"] == "ra_opt_a20"
                   and int(r["seed"]) == EVAL_SEEDS[0])
        fresh = run_simulation(workloads()[3], EVAL_SEEDS[0], factory({"kind": "ra_opt", "cpu_weight": 20.0}))
        self.assertAlmostEqual(fresh.mean_latency_ms, float(row["mean_latency_ms"]), places=9)


class BaselineStudyResultTests(unittest.TestCase):
    """Claims about the published-idea baselines, read from results/baselines/."""

    @staticmethod
    def paired() -> list[dict[str, str]]:
        with (ROOT / "results" / "baselines" / "paired.csv").open(encoding="utf-8") as file:
            return list(csv.DictReader(file))

    def test_ra_opt_has_lower_cost_than_cost_tuned_clipper_everywhere(self) -> None:
        rows = [r for r in self.paired() if r["ours"] == "ra_opt" and r["baseline"] == "clipper_j"]
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(float(r["ci_high"]) < 0 for r in rows))

    def test_stored_baseline_run_is_reproduced(self) -> None:
        with (ROOT / "results" / "baselines" / "raw_runs.csv").open(encoding="utf-8") as file:
            row = next(r for r in csv.DictReader(file) if r["policy"] == "clipper_j" and r["workload"] == "step")
        spec = {"kind": "clipper_aimd", "batch_slo_ms": 125.0, "wait": 10.0}
        fresh = run_simulation(standard_workloads()[1], int(row["seed"]), factory(spec))
        self.assertAlmostEqual(fresh.p95_latency_ms, float(row["p95_latency_ms"]), places=9)


if __name__ == "__main__":
    unittest.main()
