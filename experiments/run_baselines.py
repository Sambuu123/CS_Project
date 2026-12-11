"""Published-idea baselines: Clipper AIMD and Das et al. fixed-point interval.

Each baseline has parameters the papers leave to the operator. To be fair,
every variant is run on DEV_SEEDS and the one with the lowest mean P95 over the
four workloads is kept; all reported numbers use EVAL_SEEDS (30 seeds).

Writes results/baselines/ and thesis tables; takes under a minute.
"""

from __future__ import annotations

import statistics

from common import (
    CHARTS, DEV_SEEDS, EVAL_SEEDS, POLICIES, RESULTS, WORKLOAD_NAMES, bootstrap_ci, group, job,
    plot_style, run_jobs, write_csv, write_table,
)
from streambatch import standard_workloads

OUT = RESULTS / "baselines"
ALPHA = 20.0

CLIPPER = {
    f"clipper_s{slo:g}_w{w}": {"kind": "clipper_aimd", "batch_slo_ms": slo, "wait": float(w)}
    for slo in (31.25, 62.5, 125.0) for w in (2, 10, 20)
}
DAS = {f"das_rho{rho:g}": {"kind": "das_fixed_point", "batch": 128, "rho": rho} for rho in (0.6, 0.8, 0.9)}
OURS = {
    "fixed_128": POLICIES["fixed_128"],
    "fixed_128_w10": POLICIES["fixed_128_w10"],
    "latency_only": POLICIES["latency_only"],
    "cpu_budget": POLICIES["cpu_budget"],
    "ra_opt": {"kind": "ra_opt", "cpu_weight": ALPHA},
}
LABELS = {
    "fixed_128": "Тогтмол 128/20", "fixed_128_w10": "Тогтмол 128/10", "latency_only": "Сааталд суурилсан",
    "clipper": "Clipper AIMD", "das": "Das (тогтвортой цэг)",
    "clipper_j": "Clipper AIMD (J-д тохируулсан)", "das_j": "Das (J-д тохируулсан)", "cpu_budget": "RA-CPU", "ra_opt": r"RA-Opt ($\alpha=20$)",
}


def cpu_per_event(row: dict) -> float:
    return float(row["modeled_cpu_utilization"]) * float(row["simulated_elapsed_ms"]) / int(row["completed_events"])


def cost(row: dict) -> float:
    return float(row["mean_latency_ms"]) + ALPHA * cpu_per_event(row)


def mean_of(rows: list[dict], metric: str) -> float:
    return statistics.fmean(float(r[metric]) for r in rows)


def select(variants: dict[str, dict]) -> tuple[str, str, list[dict]]:
    """Best variant on DEV_SEEDS by mean P95 and, separately, by mean cost J."""
    rows = run_jobs([job(w, s, name, spec) for w in standard_workloads() for name, spec in variants.items()
                     for s in DEV_SEEDS])
    by_policy = group(rows, "policy")
    p95 = {name: mean_of(runs, "p95_latency_ms") for (name,), runs in by_policy.items()}
    j = {name: statistics.fmean(cost(r) for r in runs) for (name,), runs in by_policy.items()}
    best_p95, best_j = min(p95, key=p95.get), min(j, key=j.get)
    return best_p95, best_j, [{"variant": name, "dev_mean_p95_ms": p95[name], "dev_mean_cost": j[name],
                               "selected_p95": name == best_p95, "selected_cost": name == best_j}
                              for name in sorted(p95, key=p95.get)]


def main() -> None:
    clipper, clipper_j, clipper_scores = select(CLIPPER)
    das, das_j, das_scores = select(DAS)
    write_csv(OUT / "selection.csv", [{"family": "clipper", **r} for r in clipper_scores]
              + [{"family": "das", **r} for r in das_scores])
    print("selected by P95:", clipper, das, "| by J:", clipper_j, das_j)
    # *_j variants are tuned for the cost J and used only in the J comparison
    specs = {**OURS, "clipper": CLIPPER[clipper], "das": DAS[das],
             "clipper_j": CLIPPER[clipper_j], "das_j": DAS[das_j]}
    rows = run_jobs([job(w, s, name, spec) for w in standard_workloads() for name, spec in specs.items()
                     for s in EVAL_SEEDS])
    assert all(r["generated_events"] == r["completed_events"] for r in rows)
    for row in rows:
        row["cpu_ms_per_event"] = cpu_per_event(row)
        row["cost_alpha20"] = cost(row)
    write_csv(OUT / "raw_runs.csv", rows)
    cells = group(rows, "workload", "policy")

    summary, body = [], []
    order = ("fixed_128", "fixed_128_w10", "latency_only", "clipper", "das", "cpu_budget", "ra_opt")
    order_all = order + ("clipper_j", "das_j")
    for workload in WORKLOAD_NAMES:
        for name in order_all:
            runs = cells[(workload, name)]
            summary.append({
                "workload": workload, "policy": name,
                "p95_ms": mean_of(runs, "p95_latency_ms"), "mean_ms": mean_of(runs, "mean_latency_ms"),
                "cpu_util": mean_of(runs, "modeled_cpu_utilization"), "cost_alpha20": mean_of(runs, "cost_alpha20"),
                "peak_queue": mean_of(runs, "peak_queue_length"),
            })
    write_csv(OUT / "summary.csv", summary)
    by = {(s["workload"], s["policy"]): s for s in summary}
    for name in order:
        body.append([LABELS[name]] + [
            value for workload in WORKLOAD_NAMES for value in (
                f'{by[(workload, name)]["p95_ms"]:.1f}', f'{100 * by[(workload, name)]["cpu_util"]:.1f}')
        ])
    write_table("baselines_table", "l" + "rr" * 4,
                ["Арга"] + [f"{WORKLOAD_NAMES[w]} {m}" for w in WORKLOAD_NAMES for m in ("P95", r"\%")], body)

    # paired differences of our methods against the published-idea baselines
    paired, pbody = [], []
    comparisons = (("cpu_budget", "p95_latency_ms", "P95", ("clipper", "das", "fixed_128_w10")),
                   ("ra_opt", "cost_alpha20", "J", ("clipper_j", "das_j", "fixed_128_w10")))
    for ours, metric, label, bases in comparisons:
        for base in bases:
            for workload in WORKLOAD_NAMES:
                a = {r["seed"]: float(r[metric]) for r in cells[(workload, ours)]}
                b = {r["seed"]: float(r[metric]) for r in cells[(workload, base)]}
                diffs = [a[s] - b[s] for s in EVAL_SEEDS]
                low, high = bootstrap_ci(diffs)
                rel = statistics.fmean(diffs) / statistics.fmean(b.values())
                paired.append({"ours": ours, "baseline": base, "metric": label, "workload": workload,
                               "difference": statistics.fmean(diffs), "relative": rel, "ci_low": low, "ci_high": high})
            pbody.append([LABELS[ours], LABELS[base], label] + [
                f'{100 * p["relative"]:+.1f}' + ("" if p["ci_low"] < 0 < p["ci_high"] else "*")
                for p in paired[-4:]
            ])
    write_csv(OUT / "paired.csv", paired)
    write_table("baselines_paired_table", "lllrrrr",
                ["Арга", "Суурь", "Хэмжүүр"] + [WORKLOAD_NAMES[w] for w in WORKLOAD_NAMES], pbody)
    for p in paired:
        print(f'{p["ours"]:10} vs {p["baseline"]:13} {p["metric"]:3} {p["workload"]:11} '
              f'{100 * p["relative"]:+6.1f}%  [{p["ci_low"]:+.2f}, {p["ci_high"]:+.2f}]')
    for s in summary:
        print(f'{s["workload"]:11} {s["policy"]:14} p95 {s["p95_ms"]:8.1f} mean {s["mean_ms"]:7.1f} '
              f'cpu {100 * s["cpu_util"]:5.1f}% J {s["cost_alpha20"]:7.2f}')

    plt = plot_style()
    fig, axes = plt.subplots(1, 4, figsize=(11, 3.2))
    colors = {"fixed_128": "#52514e", "fixed_128_w10": "#eb6834", "latency_only": "#2a78d6", "clipper": "#d4a017",
              "das": "#a3a299", "cpu_budget": "#4a3aa7", "ra_opt": "#1baf7a"}
    for axis, workload in zip(axes, WORKLOAD_NAMES):
        for name in order:
            s = by[(workload, name)]
            axis.scatter(100 * s["cpu_util"], s["p95_ms"], color=colors[name], s=36, zorder=3,
                         label=LABELS[name].replace(r"($\alpha=20$)", "α=20"))
        axis.set_title(WORKLOAD_NAMES[workload], fontsize=10)
        axis.set_xlabel("Завгүй хувь (%)")
        if workload == "bursty":
            axis.set_yscale("log")
    axes[0].set_ylabel("P95 саатал (мс)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncols=7, bbox_to_anchor=(0.5, -0.1), fontsize=8)
    fig.tight_layout()
    fig.savefig(CHARTS / "baselines.png")
    plt.close(fig)


if __name__ == "__main__":
    main()
