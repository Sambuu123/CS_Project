"""Wall-clock comparison of RA-K (count trigger) and RA-Opt (wait trigger).

Three workloads without overload, seeds 401-410, alpha = 20 and 50, all runs
shuffled; W = 3 and 10 ms constant as references. Cost = mean latency + alpha *
busy time per event. The primary comparison, fixed before running: paired
median of RA-K minus RA-Opt per workload and alpha, 95% CI. Takes about 50 min.
Use --report-only to redo the table.
"""

from __future__ import annotations

import csv
import os
import random
import statistics
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from common import RESULTS, WORKLOAD_NAMES, factory, write_csv, write_table
from run_admission import scale
from run_realtime import SIZES, fit
from run_realtime_cpu import median_ci, platform_profile
from streambatch import SimulationConfig, capacity_per_s, standard_workloads
from streambatch.realtime import calibrate, run_realtime

OUT = RESULTS / "realtime_count"
SEEDS = tuple(range(401, 411))
SCENARIOS = ("steady", "step", "sinusoidal")
ONLINE = {"batch": 128, "prior_h_ms": 2.0, "prior_c_ms": 0.48}
SPECS = {
    **{f"ra_k_{a}": {"kind": "ra_k", "wait": 25.0, "cpu_weight": float(a), **ONLINE} for a in (20, 50)},
    **{f"ra_opt_{a}": {"kind": "ra_opt", "cpu_weight": float(a), **ONLINE} for a in (20, 50)},
    "W3": {"kind": "fixed", "batch": 128, "wait": 3.0}, "W10": {"kind": "fixed", "batch": 128, "wait": 10.0},
}


def report(rows: list[dict]) -> None:
    print("profiles:", sorted({r["profile"] for r in rows}))
    cells: dict = {}
    for r in rows:
        busy = float(r["busy_fraction"]) * float(r["elapsed_ms"]) / int(r["completed_events"])
        cells.setdefault((r["scenario"], r["policy"]), {})[int(r["seed"])] = (float(r["mean_latency_ms"]), busy)
    summary, body = [], []
    for scenario in SCENARIOS:
        for a in (20, 50):
            cost = {p: {s: m + a * b for s, (m, b) in cells[(scenario, p)].items()} for p in SPECS}
            mine, other = cost[f"ra_k_{a}"], cost[f"ra_opt_{a}"]
            diffs = [100 * (mine[s] / other[s] - 1) for s in mine]
            low, high = median_ci(diffs)
            med = {p: statistics.median(c.values()) for p, c in cost.items()}
            row = {"scenario": scenario, "alpha": a, "ra_k": med[f"ra_k_{a}"], "ra_opt": med[f"ra_opt_{a}"], "W3": med["W3"],
                   "W10": med["W10"], "diff_pct": statistics.median(diffs), "ci_low": low, "ci_high": high, "wins": sum(d < 0 for d in diffs)}
            summary.append(row)
            print(row)
            body.append([WORKLOAD_NAMES[scenario], str(a), *(f"{row[p]:.1f}" for p in ("ra_k", "ra_opt", "W3", "W10")),
                         f"{row['diff_pct']:+.1f} [{low:+.1f}; {high:+.1f}]", f"{row['wins']}/{len(diffs)}"])
    write_csv(OUT / "summary.csv", summary)
    write_table("realtime_count_table", "lrrrrrrr", ["Ачаалал", r"$\alpha$", "RA-K", "RA-Opt", "$W=3$", "$W=10$",
                r"RA-K хасах RA-Opt, \% [95\% ИИ]", "Ялалт"], body)


def main() -> None:
    if "--report-only" in sys.argv:
        with (OUT / "raw_runs.csv").open(encoding="utf-8") as file:
            return report(list(csv.DictReader(file)))
    core = max(os.sched_getaffinity(0))
    os.sched_setaffinity(0, {core})
    calibration, rows = [], []
    with tempfile.TemporaryDirectory(dir=Path.cwd(), prefix=".realtime_") as temp:
        disk = Path(temp)

        def measure(phase: str) -> float:
            h, c, r2 = fit(calibrate(disk, SIZES, 40))
            calibration.append({"phase": phase, "profile": platform_profile(), "core": core, "h_ms": h, "c_ms": c, "r2": r2})
            print(calibration[-1], flush=True)
            return capacity_per_s(h, c)

        capacity = measure("before")
        workloads = {w.name: scale(w, capacity, w.name) for w in standard_workloads() if w.name in SCENARIOS}
        plan = [(w, p, s) for s in SEEDS for w in SCENARIOS for p in SPECS]
        random.Random(2030).shuffle(plan)
        for index, (scenario, name, seed) in enumerate(plan, 1):
            result = run_realtime(workloads[scenario], seed, factory(SPECS[name]), disk, SimulationConfig(), name)
            assert result.completed_events == result.stored_rows == result.generated_events
            rows.append({"order": index, "scenario": scenario, "capacity": capacity, "profile": platform_profile(), **asdict(result)})
            write_csv(OUT / "raw_runs.csv", rows)
            print(f"{index}/{len(plan)} {scenario} {name} {seed} mean={result.mean_latency_ms:.1f}", flush=True)
        measure("after")
    write_csv(OUT / "calibration_fit.csv", calibration)
    report(rows)


if __name__ == "__main__":
    main()
