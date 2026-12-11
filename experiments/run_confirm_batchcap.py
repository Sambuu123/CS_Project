"""Confirmatory test of one change to RA-Opt: start the batch cap at its maximum.

The change was found while inspecting the worst cell of the generalization
study (and seen again in the wall-clock RA-Opt-CPU study), so it must be tested
on data that played no part in finding it. Fixed before running:

* data: arrival seeds 201-230 (never used before), held-out shapes drawn with a
  new shape seed (3031), all four cost settings, plus the four standard
  workloads at the base cost: 20 cells x 30 seeds;
* comparison: RA-Opt (batch cap starts at 32) vs RA-Opt-B128, paired per seed;
* the change is accepted if (1) the mean cost J over all cells is lower and
  (2) no cell is worse by more than 0.5% with a 95% CI above zero.

Writes results/confirm_batchcap/ and a thesis table; takes a couple of minutes.
"""

from __future__ import annotations

import statistics

from common import RESULTS, WORKLOAD_NAMES, bootstrap_ci, group, job, run_jobs, write_csv, write_table
from run_generalization import ALPHA, COST_NAMES, COSTS, WORKLOADS, cost
from streambatch import capacity_per_s, heldout_workloads, standard_workloads

OUT = RESULTS / "confirm_batchcap"
SEEDS = tuple(range(201, 231))
SHAPE_SEED = 3031
TOLERANCE = 0.005
BASE = {"kind": "ra_opt", "cpu_weight": ALPHA, "prior_h_ms": 2.0, "prior_c_ms": 0.48}
SPECS = {"ra_opt": BASE, "ra_opt_b128": {**BASE, "batch": 128}}


def main() -> None:
    jobs = []
    for cost_name, (h, c) in COSTS.items():
        overrides = {"batch_overhead_ms": h, "per_event_service_ms": c}
        workloads = list(heldout_workloads(capacity_per_s(h, c), shape_seed=SHAPE_SEED))
        if cost_name == "base":
            workloads += standard_workloads()
        jobs += [job(w, s, name, spec, overrides, cost=cost_name)
                 for w in workloads for name, spec in SPECS.items() for s in SEEDS]
    rows = run_jobs(jobs)
    assert all(r["generated_events"] == r["completed_events"] for r in rows)
    for row in rows:
        row["cost_alpha20"] = cost(row)
    write_csv(OUT / "raw_runs.csv", rows)

    cells = group(rows, "cost", "workload", "policy")
    names = {**WORKLOADS, **WORKLOAD_NAMES}
    summary, body = [], []
    for (cost_name, workload) in dict.fromkeys((k[0], k[1]) for k in cells):
        base = {r["seed"]: r for r in cells[(cost_name, workload, "ra_opt")]}
        new = {r["seed"]: r for r in cells[(cost_name, workload, "ra_opt_b128")]}
        rel = [new[s]["cost_alpha20"] / base[s]["cost_alpha20"] - 1 for s in SEEDS]
        p95 = [float(new[s]["p95_latency_ms"]) / float(base[s]["p95_latency_ms"]) - 1 for s in SEEDS]
        low, high = bootstrap_ci(rel)
        record = {"cost": cost_name, "workload": workload, "j_change": statistics.fmean(rel),
                  "ci_low": low, "ci_high": high, "p95_change": statistics.fmean(p95),
                  "worse": high > 0 and low > 0 and statistics.fmean(rel) > TOLERANCE}
        summary.append(record)
        body.append([COST_NAMES[cost_name], names[workload], f"{100 * record['j_change']:+.2f}",
                     f"[{100 * low:+.2f}; {100 * high:+.2f}]", f"{100 * record['p95_change']:+.2f}"])
    write_csv(OUT / "summary.csv", summary)
    write_table("confirm_batchcap_table", "llrrr",
                ["Зардал $(h, c)$", "Ачаалал", r"$\Delta J$, \%", r"95\% ИИ", r"$\Delta$P95, \%"], body)

    mean_change = statistics.fmean(r["j_change"] for r in summary)
    worse = [r for r in summary if r["worse"]]
    accepted = mean_change < 0 and not worse
    verdict = {"cells": len(summary), "mean_j_change": mean_change,
               "min_j_change": min(r["j_change"] for r in summary),
               "max_j_change": max(r["j_change"] for r in summary),
               "significantly_better": sum(r["ci_high"] < 0 for r in summary),
               "worse_cells": len(worse), "accepted": accepted}
    write_csv(OUT / "verdict.csv", [verdict])
    for b in body:
        print(" | ".join(b))
    print(verdict)


if __name__ == "__main__":
    main()
