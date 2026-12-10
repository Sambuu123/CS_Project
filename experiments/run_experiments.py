"""Main matrix: 4 workloads x 7 policies x 30 evaluation seeds (840 runs)."""

from __future__ import annotations

import statistics

from common import (
    EVAL_SEEDS,
    CHARTS,
    COLORS,
    MARKERS,
    POLICIES,
    POLICY_NAMES,
    RESULTS,
    WORKLOAD_NAMES,
    bootstrap_ci,
    group,
    job,
    mean,
    paired_difference,
    plain_log,
    plot_style,
    run_jobs,
    write_csv,
    write_table,
)
from streambatch import standard_workloads

LABELS = {"workload", "policy", "seed"}


def aggregate(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    summary = []
    for (workload, policy), runs in group(rows, "workload", "policy").items():
        result: dict[str, object] = {"workload": workload, "policy": policy, "runs": len(runs)}
        for metric in (key for key in runs[0] if key not in LABELS):
            values = [float(run[metric]) for run in runs]
            result[f"{metric}_mean"] = statistics.fmean(values)
            result[f"{metric}_stdev"] = statistics.stdev(values)
            if metric in ("p95_latency_ms", "mean_latency_ms"):
                result[f"{metric}_ci_low"], result[f"{metric}_ci_high"] = bootstrap_ci(values)
        summary.append(result)
    return summary


def write_summary_table(summary: list[dict[str, object]]) -> None:
    body = []
    for row in summary:
        body.append(
            [
                WORKLOAD_NAMES[str(row["workload"])],
                POLICY_NAMES[str(row["policy"])],
                f'{row["p95_latency_ms_mean"]:.1f}',
                f'[{row["p95_latency_ms_ci_low"]:.1f}; {row["p95_latency_ms_ci_high"]:.1f}]',
                f'{row["mean_latency_ms_mean"]:.1f}',
                f'{100 * row["modeled_cpu_utilization_mean"]:.1f}',
                f'{row["peak_modeled_memory_bytes_mean"] / 1e6:.3f}',
                f'{100 * row["deadline_violation_rate_mean"]:.1f}',
            ]
        )
    write_table(
        "summary_table",
        "llrrrrrr",
        ["Ачаалал", "Арга", "P95", r"95\% ИИ", "Дундаж", r"Завгүй (\%)", "Буфер (МБ)", r"Зөрчил (\%)"],
        body,
        groups=len(POLICIES),
    )


def write_paired_table(rows: list[dict[str, object]]) -> None:
    groups = group(rows, "workload", "policy")
    body, records = [], []
    for workload in WORKLOAD_NAMES:
        for baseline in ("latency_only", "fixed_128", "fixed_128_w10", "resource_aware"):
            first, second = groups[(workload, "cpu_budget")], groups[(workload, baseline)]
            p95 = paired_difference(first, second, "p95_latency_ms")
            avg = paired_difference(first, second, "mean_latency_ms")
            cpu = [100 * v for v in paired_difference(first, second, "modeled_cpu_utilization")]
            body.append(
                [WORKLOAD_NAMES[workload], POLICY_NAMES[baseline]]
                + [f"${d:+.1f}$ [{lo:.1f}; {hi:.1f}]" for d, lo, hi in (p95, avg, cpu)]
            )
            for metric, (d, lo, hi) in (("p95_ms", p95), ("mean_ms", avg), ("cpu_points", cpu)):
                records.append(
                    {"workload": workload, "baseline": baseline, "metric": metric,
                     "difference": d, "ci_low": lo, "ci_high": hi}
                )
    write_csv(RESULTS / "paired_differences.csv", records)
    write_table(
        "paired_table",
        "llrrr",
        ["Ачаалал", "Харьцуулсан арга", "ΔP95 (мс)", "ΔДундаж (мс)", "ΔЗавгүй (нэгж хувь)"],
        body,
        groups=4,
    )


def write_performance_plot(summary: list[dict[str, object]]) -> None:
    plt = plot_style()
    cells = {(row["workload"], row["policy"]): row for row in summary}
    policies = list(POLICIES)
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.2))
    panels = (
        ("p95_latency_ms_mean", 1.0, "P95 саатал (мс, логарифм хуваарь)"),
        ("modeled_cpu_utilization_mean", 100.0, "Боловсруулагчийн завгүй хувь (%)"),
    )
    for axis, (metric, scale, title) in zip(axes, panels):
        for offset, policy in enumerate(policies):
            axis.plot(
                [i + (offset - (len(policies) - 1) / 2) * 0.115 for i in range(4)],
                [scale * cells[(w, policy)][metric] for w in WORKLOAD_NAMES],
                MARKERS[policy],
                markersize=8,
                markeredgecolor="white",
                color=COLORS[policy],
                label=POLICY_NAMES[policy],
            )
        for boundary in (0.5, 1.5, 2.5):
            axis.axvline(boundary, color="#e1e0d9", linewidth=0.8)
        axis.set_xticks(range(4), WORKLOAD_NAMES.values())
        axis.grid(axis="x", visible=False)
        axis.set_title(title, fontsize=10)
    plain_log(axes[0], (10, 20, 50, 100, 200, 500, 1000, 2000))
    axes[0].axhline(250, color="#898781", linestyle="--", linewidth=1)
    axes[0].text(-0.45, 265, "зорилт 250 мс", fontsize=8, color="#52514e")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncols=4, bbox_to_anchor=(0.5, -0.1))
    fig.tight_layout()
    fig.savefig(CHARTS / "performance.png")
    plt.close(fig)


def main() -> None:
    rows = run_jobs(
        [
            job(workload, seed, policy, spec)
            for workload in standard_workloads()
            for policy, spec in POLICIES.items()
            for seed in EVAL_SEEDS
        ]
    )
    assert all(row["generated_events"] == row["completed_events"] for row in rows)
    summary = aggregate(rows)
    write_csv(RESULTS / "raw_runs.csv", rows)
    write_csv(RESULTS / "summary.csv", summary)
    write_summary_table(summary)
    write_paired_table(rows)
    write_performance_plot(summary)
    print(f"runs={len(rows)}")
    for (workload, policy), runs in group(rows, "workload", "policy").items():
        print(
            f"{workload:11}{policy:15} p95={mean(runs, 'p95_latency_ms'):7.1f} "
            f"mean={mean(runs, 'mean_latency_ms'):6.1f} "
            f"cpu={100 * mean(runs, 'modeled_cpu_utilization'):5.1f}% "
            f"mem={mean(runs, 'peak_modeled_memory_bytes') / 1e6:.3f} "
            f"miss={100 * mean(runs, 'deadline_violation_rate'):5.1f}% "
            f"queue={mean(runs, 'peak_queue_length'):.1f}"
        )


if __name__ == "__main__":
    main()
