"""Robust analysis of the wall-clock RA-Opt study (run_realtime_optimal.py).

Some runs hit machine stalls (background processes, slow fsync): the queue
backs up for seconds and the mean of a cell is dominated by one run. Stalls hit
every policy, so the analysis uses medians and paired per-seed differences
(the same seed gives the same arrivals) with a bootstrap CI of the median.

Inputs:  results/realtime_optimal/raw_runs.csv and rep*/raw_runs.csv
Outputs: results/realtime_optimal/robust_*.csv, LaTeX tables, thesis/Chart/realtime_optimal.png
"""

from __future__ import annotations

import csv
import random
import statistics
from pathlib import Path

from common import CHARTS, RESULTS, WORKLOAD_NAMES, plot_style, write_csv, write_table

OUT = RESULTS / "realtime_optimal"
FIXED = ("fixed_W2", "fixed_W5", "fixed_W10", "fixed_W20")
ALPHAS = (20.0, 50.0)
STALL_P95_MS = 250.0  # the latency target of the thesis
LABELS = {
    "fixed_W2": "Тогтмол 128/2", "fixed_W5": "Тогтмол 128/5", "fixed_W10": "Тогтмол 128/10",
    "fixed_W20": "Тогтмол 128/20", "ra_opt_a20": "RA-Opt α=20", "ra_opt_a50": "RA-Opt α=50",
    "cpu_budget": "RA-CPU",
}
COLORS = {"fixed_W2": "#c3c2b7", "fixed_W5": "#a3a299", "fixed_W10": "#eb6834", "fixed_W20": "#52514e",
          "ra_opt_a20": "#1baf7a", "ra_opt_a50": "#2a78d6", "cpu_budget": "#4a3aa7"}


def load() -> list[dict]:
    rows = []
    for path in [OUT / "raw_runs.csv", *sorted(OUT.glob("rep*/raw_runs.csv"))]:
        replication = path.parent.name if path.parent != OUT else "rep1"
        with path.open(encoding="utf-8") as file:
            for row in csv.DictReader(file):
                row["replication"] = replication
                row["seed"] = int(row["seed"])
                rows.append(row)
    return rows


def load_simulated() -> list[dict]:
    rows = []
    for path in [OUT / "simulated_runs.csv", *sorted(OUT.glob("rep*/simulated_runs.csv"))]:
        if path.exists():
            with path.open(encoding="utf-8") as file:
                rows += list(csv.DictReader(file))
    return rows


def cpu_per_event(row: dict) -> float:
    return float(row["process_cpu_ms"]) / int(row["completed_events"])


def busy_per_event(row: dict) -> float:
    return float(row["busy_fraction"]) * float(row["elapsed_ms"]) / int(row["completed_events"])


def cost(row: dict, alpha: float, resource: str = "cpu") -> float:
    per_event = cpu_per_event(row) if resource == "cpu" else busy_per_event(row)
    return float(row["mean_latency_ms"]) + alpha * per_event


def median_ci(values: list[float], samples: int = 4000) -> tuple[float, float]:
    """Percentile bootstrap 95% CI of the median (fixed seed)."""
    rng = random.Random(2026)
    medians = sorted(statistics.median(rng.choices(values, k=len(values))) for _ in range(samples))
    return medians[int(0.025 * samples)], medians[int(0.975 * samples) - 1]


def by_seed(rows: list[dict], workload: str, policy: str) -> dict[int, dict]:
    return {r["seed"]: r for r in rows if r["workload"] == workload and r["policy"] == policy}


def main() -> None:
    rows = load()
    seeds = sorted({r["seed"] for r in rows})
    print(f"runs={len(rows)} seeds={len(seeds)} replications={sorted({r['replication'] for r in rows})}")

    # 1. stalls per policy
    stalls = []
    for policy in LABELS:
        part = [r for r in rows if r["policy"] == policy and r["workload"] != "bursty"]
        stalls.append({"policy": policy, "runs": len(part),
                       "stalled": sum(float(r["p95_latency_ms"]) > STALL_P95_MS for r in part)})
    write_csv(OUT / "robust_stalls.csv", stalls)
    print("stalls (non-bursty, P95 > 250 ms):", {s["policy"]: f'{s["stalled"]}/{s["runs"]}' for s in stalls})

    # 2. per-cell medians
    overview = []
    for workload in WORKLOAD_NAMES:
        for policy in LABELS:
            cell = list(by_seed(rows, workload, policy).values())
            record = {
                "workload": workload, "policy": policy, "runs": len(cell),
                "mean_latency_ms": statistics.median(float(r["mean_latency_ms"]) for r in cell),
                "p95_ms": statistics.median(float(r["p95_latency_ms"]) for r in cell),
                "cpu_ms_per_event": statistics.median(cpu_per_event(r) for r in cell),
                "busy_ms_per_event": statistics.median(busy_per_event(r) for r in cell),
            }
            for alpha in ALPHAS:
                record[f"j_cpu_a{alpha:g}"] = statistics.median(cost(r, alpha) for r in cell)
                record[f"j_busy_a{alpha:g}"] = statistics.median(cost(r, alpha, "busy") for r in cell)
            if policy.startswith("ra_opt"):
                record["final_wait_ms"] = statistics.median(float(r["final_wait_ms"]) for r in cell)
                record["h_hat"] = statistics.median(float(r["h_hat"]) for r in cell)
                record["c_hat"] = statistics.median(float(r["c_hat"]) for r in cell)
            overview.append(record)
    write_csv(OUT / "robust_overview.csv", overview)
    cell_of = {(o["workload"], o["policy"]): o for o in overview}

    # 3. paired comparisons
    paired, body = [], []
    for workload in WORKLOAD_NAMES:
        for alpha in ALPHAS:
            opt = by_seed(rows, workload, f"ra_opt_a{alpha:g}")
            # hindsight best fixed W: lowest median J on all seeds (favours the fixed policy)
            best = min(FIXED, key=lambda p: cell_of[(workload, p)][f"j_cpu_a{alpha:g}"])
            record = {"workload": workload, "alpha": alpha, "best_fixed": best}
            for name, other in (("fixed", by_seed(rows, workload, best)),
                                ("ra_cpu", by_seed(rows, workload, "cpu_budget"))):
                common_seeds = sorted(set(opt) & set(other))
                diffs = [cost(opt[s], alpha) - cost(other[s], alpha) for s in common_seeds]
                low, high = median_ci(diffs)
                record.update({
                    f"median_diff_vs_{name}": statistics.median(diffs),
                    f"ci_low_vs_{name}": low, f"ci_high_vs_{name}": high,
                    f"wins_vs_{name}": sum(d < 0 for d in diffs), "pairs": len(diffs),
                })
            paired.append(record)
            o, f, c = (cell_of[(workload, p)] for p in (f"ra_opt_a{alpha:g}", best, "cpu_budget"))
            key = f"j_cpu_a{alpha:g}"
            body.append([
                WORKLOAD_NAMES[workload], f"{alpha:g}",
                f"{o[key]:.1f}", f"{f[key]:.1f} ({best.removeprefix('fixed_W')})", f"{c[key]:.1f}",
                f'{record["median_diff_vs_fixed"]:+.1f} [{record["ci_low_vs_fixed"]:+.1f}; {record["ci_high_vs_fixed"]:+.1f}]',
                f'{record["wins_vs_fixed"]}/{record["pairs"]}',
                f'{record["median_diff_vs_ra_cpu"]:+.1f} [{record["ci_low_vs_ra_cpu"]:+.1f}; {record["ci_high_vs_ra_cpu"]:+.1f}]',
                f'{record["wins_vs_ra_cpu"]}/{record["pairs"]}',
            ])
            print(f'{workload:11} a={alpha:<3g} RA-Opt {o[key]:7.2f} best fixed {best:9} {f[key]:7.2f} '
                  f'RA-CPU {c[key]:7.2f} | vs fixed {record["median_diff_vs_fixed"]:+6.2f} '
                  f'[{record["ci_low_vs_fixed"]:+.2f},{record["ci_high_vs_fixed"]:+.2f}] '
                  f'wins {record["wins_vs_fixed"]}/{record["pairs"]} | vs RA-CPU {record["median_diff_vs_ra_cpu"]:+6.2f} '
                  f'[{record["ci_low_vs_ra_cpu"]:+.2f},{record["ci_high_vs_ra_cpu"]:+.2f}] wins {record["wins_vs_ra_cpu"]}/{record["pairs"]}')
    write_csv(OUT / "robust_paired.csv", paired)
    write_table(
        "realtime_optimal_table", "llrrrrrrr",
        ["Ачаалал", r"$\alpha$", "RA-Opt", r"Тогтмол ($W$)", "RA-CPU",
         r"$-$ тогтмол [95\% ИИ]", "Ялалт", r"$-$ RA-CPU [95\% ИИ]", "Ялалт"],
        body, groups=len(ALPHAS),
    )

    # 4. model error: simulator with calibrated constants vs measurement
    simulated = load_simulated()
    errors = []
    for workload in WORKLOAD_NAMES:
        for policy in LABELS:
            sim = {int(r["seed"]): float(r["mean_latency_ms"]) for r in simulated
                   if r["workload"] == workload and r["policy"] == policy}
            real = by_seed(rows, workload, policy)
            rel = [(float(real[s]["mean_latency_ms"]) - sim[s]) / sim[s] for s in real if s in sim]
            if rel:
                errors.append({"workload": workload, "policy": policy,
                               "median_rel_error": statistics.median(rel)})
    write_csv(OUT / "robust_model_error.csv", errors)

    # 5. figure: median latency vs median CPU per event
    plt = plot_style()
    fig, axes = plt.subplots(1, 4, figsize=(11, 3.2))
    for axis, workload in zip(axes, WORKLOAD_NAMES):
        line = sorted((cell_of[(workload, p)]["cpu_ms_per_event"], cell_of[(workload, p)]["mean_latency_ms"])
                      for p in FIXED)
        axis.plot(*zip(*line), color="#c3c2b7", linewidth=1, zorder=1)
        for policy in LABELS:
            o = cell_of[(workload, policy)]
            axis.scatter(o["cpu_ms_per_event"], o["mean_latency_ms"], color=COLORS[policy], s=30,
                         zorder=3, label=LABELS[policy])
        axis.set_title(WORKLOAD_NAMES[workload], fontsize=10)
        axis.set_xlabel("CPU хугацаа / бичлэг (мс)")
    axes[0].set_ylabel("Дундаж саатлын медиан (мс)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncols=7, bbox_to_anchor=(0.5, -0.1), fontsize=8)
    fig.tight_layout()
    fig.savefig(CHARTS / "realtime_optimal.png")
    plt.close(fig)


if __name__ == "__main__":
    main()
