"""Held-out generalization: new workload shapes and new service-cost parameters.

Every controller keeps the settings chosen on the four standard workloads with
h = 2 ms, c = 0.48 ms (including RA-Opt's priors, which are therefore wrong in
three of the four cost settings). Nothing is re-tuned. For each cell the best
fixed W with B = 128 is found afterwards on the same seeds (an oracle no online
method can match); results are reported as regret against that oracle.

Writes results/generalization/ and thesis tables; takes a few minutes.
"""

from __future__ import annotations

import statistics

from common import (
    CHARTS, EVAL_SEEDS, RESULTS, bootstrap_ci, group, job, plot_style, run_jobs, write_csv, write_table,
)
from streambatch import capacity_per_s, heldout_workloads

OUT = RESULTS / "generalization"
ALPHA = 20.0
COSTS = {  # name: (h, c)
    "base": (2.0, 0.48),
    "io_heavy": (6.0, 0.40),
    "light_overhead": (0.5, 0.48),
    "cpu_heavy": (2.0, 0.90),
}
COST_NAMES = {"base": "Үндсэн (2, 0.48)", "io_heavy": "Бэлтгэл их (6, 0.40)",
              "light_overhead": "Бэлтгэл бага (0.5, 0.48)", "cpu_heavy": "Бичлэг үнэтэй (2, 0.90)"}
WORKLOADS = {"ramp": "Шугаман өсөлт", "onoff": "Асаах/унтраах", "flash": "Огцом оргил", "diurnal": "Өдрийн мөчлөг"}
POLICIES = {
    "fixed_128": {"kind": "fixed", "batch": 128},
    "fixed_128_w10": {"kind": "fixed", "batch": 128, "wait": 10.0},
    "latency_only": {"kind": "latency_only"},
    "clipper": {"kind": "clipper_aimd", "batch_slo_ms": 125.0, "wait": 10.0},
    "das": {"kind": "das_fixed_point", "batch": 128, "rho": 0.9},
    "cpu_budget": {"kind": "cpu_budget"},
    "ra_opt": {"kind": "ra_opt", "cpu_weight": ALPHA, "prior_h_ms": 2.0, "prior_c_ms": 0.48},
}
LABELS = {"fixed_128": "Тогтмол 128/20", "fixed_128_w10": "Тогтмол 128/10", "latency_only": "Сааталд суурилсан",
          "clipper": "Clipper AIMD", "das": "Das", "cpu_budget": "RA-CPU", "ra_opt": "RA-Opt"}
# Found after inspecting the worst cell, so reported only as a diagnostic:
# RA-Opt with the batch cap at its maximum from the start.
DIAGNOSTIC = {"ra_opt_b128": {**POLICIES["ra_opt"], "batch": 128}}
GRID = (2, 3, 4, 5, 7, 10, 14, 20, 30, 40)


def cost(row: dict) -> float:
    per_event = float(row["modeled_cpu_utilization"]) * float(row["simulated_elapsed_ms"]) / int(row["completed_events"])
    return float(row["mean_latency_ms"]) + ALPHA * per_event


def main() -> None:
    jobs = []
    for cost_name, (h, c) in COSTS.items():
        overrides = {"batch_overhead_ms": h, "per_event_service_ms": c}
        for workload in heldout_workloads(capacity_per_s(h, c)):
            specs = {**POLICIES, **DIAGNOSTIC, **{f"grid_w{w}": {"kind": "fixed", "batch": 128, "wait": float(w)} for w in GRID}}
            jobs += [job(workload, seed, name, spec, overrides, cost=cost_name)
                     for name, spec in specs.items() for seed in EVAL_SEEDS]
    rows = run_jobs(jobs)
    assert all(r["generated_events"] == r["completed_events"] for r in rows)
    for row in rows:
        row["cost_alpha20"] = cost(row)
    write_csv(OUT / "raw_runs.csv", rows)

    cells = group(rows, "cost", "workload", "policy")
    summary = []
    for cost_name in COSTS:
        for workload in WORKLOADS:
            grid_means = {w: statistics.fmean(r["cost_alpha20"] for r in cells[(cost_name, workload, f"grid_w{w}")])
                          for w in GRID}
            oracle_w = min(grid_means, key=grid_means.get)
            oracle = {r["seed"]: r["cost_alpha20"] for r in cells[(cost_name, workload, f"grid_w{oracle_w}")]}
            for name in (*POLICIES, *DIAGNOSTIC):
                runs = cells[(cost_name, workload, name)]
                regret = [r["cost_alpha20"] / oracle[r["seed"]] - 1 for r in runs]
                low, high = bootstrap_ci(regret)
                summary.append({
                    "cost": cost_name, "workload": workload, "policy": name, "oracle_wait_ms": oracle_w,
                    "cost_alpha20": statistics.fmean(r["cost_alpha20"] for r in runs),
                    "regret": statistics.fmean(regret), "regret_low": low, "regret_high": high,
                    "p95_ms": statistics.fmean(float(r["p95_latency_ms"]) for r in runs),
                    "busy": statistics.fmean(float(r["modeled_cpu_utilization"]) for r in runs),
                })
    write_csv(OUT / "summary.csv", summary)
    diagnostic = [s for s in summary if s["policy"] in DIAGNOSTIC]
    summary = [s for s in summary if s["policy"] not in DIAGNOSTIC]
    regrets = [d["regret"] for d in diagnostic]
    print(f"diagnostic ra_opt_b128: mean {100 * statistics.fmean(regrets):.2f}% max {100 * max(regrets):.2f}%")

    # per method: mean, median and worst regret over the 16 cells, and wins
    by_policy = group(summary, "policy")
    overall, body = [], []
    for name in POLICIES:
        regrets = [s["regret"] for s in by_policy[(name,)]]
        p95_wins = 0
        for s in by_policy[(name,)]:
            others = [o["p95_ms"] for o in summary if o["cost"] == s["cost"] and o["workload"] == s["workload"]]
            p95_wins += s["p95_ms"] == min(others)
        best = sum(1 for s in by_policy[(name,)] if s["regret"] == min(
            o["regret"] for o in summary if o["cost"] == s["cost"] and o["workload"] == s["workload"]))
        overall.append({"policy": name, "mean_regret": statistics.fmean(regrets),
                        "median_regret": statistics.median(regrets), "max_regret": max(regrets),
                        "best_cost_cells": best, "best_p95_cells": p95_wins})
        body.append([LABELS[name], f"{100 * statistics.fmean(regrets):.1f}", f"{100 * statistics.median(regrets):.1f}",
                     f"{100 * max(regrets):.1f}", f"{best}/16", f"{p95_wins}/16"])
    write_csv(OUT / "overall.csv", overall)
    write_table("generalization_table", "lrrrrr",
                ["Арга", r"Дундаж \%", r"Медиан \%", r"Хамгийн муу \%", "J-ээр шилдэг", "P95-аар шилдэг"], body)

    cbody = []
    for cost_name in COSTS:
        for workload in WORKLOADS:
            cell = {s["policy"]: s for s in summary if s["cost"] == cost_name and s["workload"] == workload}
            cbody.append([COST_NAMES[cost_name] if workload == "ramp" else "", WORKLOADS[workload],
                          f'{cell["ra_opt"]["oracle_wait_ms"]}'] + [
                f'{100 * cell[name]["regret"]:.1f}' for name in ("fixed_128_w10", "clipper", "das", "cpu_budget", "ra_opt")])
    write_table("generalization_cells_table", "llrrrrrr",
                ["Зардал $(h, c)$", "Ачаалал", r"$W_{\mathrm{oracle}}$", "128/10", "Clipper", "Das", "RA-CPU", "RA-Opt"],
                cbody, groups=4)

    for o in overall:
        print(f'{o["policy"]:14} mean {100 * o["mean_regret"]:6.1f}% median {100 * o["median_regret"]:6.1f}% '
              f'max {100 * o["max_regret"]:6.1f}%  best J {o["best_cost_cells"]:2}/16  best P95 {o["best_p95_cells"]:2}/16')
    for row in cbody:
        print(" | ".join(row))

    plt = plot_style()
    fig, axis = plt.subplots(figsize=(7.5, 3.2))
    names = list(POLICIES)
    data = [[100 * s["regret"] for s in by_policy[(name,)]] for name in names]
    axis.boxplot(data, orientation="horizontal", tick_labels=[LABELS[n] for n in names], showfliers=True,
                 medianprops={"color": "#1baf7a", "linewidth": 2})
    axis.set_xscale("symlog", linthresh=10)
    axis.set_xlabel("Шилдэг тогтмол W-ээс илүү зардал, % (16 нөхцөл, symlog)")
    axis.axvline(0, color="#898781", linewidth=0.8)
    fig.tight_layout()
    fig.savefig(CHARTS / "generalization.png")
    plt.close(fig)


if __name__ == "__main__":
    main()
