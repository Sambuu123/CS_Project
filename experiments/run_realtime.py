"""Wall-clock validation: calibrate S(b), run controllers on real batch work,
then simulate the same arrivals with the calibrated constants. Takes ~35 min."""

from __future__ import annotations

import argparse
import csv
import random
import statistics
import tempfile
from dataclasses import asdict, replace
from pathlib import Path

from common import (
    CHARTS, COLORS, EVAL_SEEDS, MARKERS, POLICIES, POLICY_NAMES, RESULTS, WORKLOAD_NAMES,
    factory, group, job, mean, plain_log, plot_style, run_jobs, write_csv, write_table,
)
from streambatch import SimulationConfig, standard_workloads
from streambatch.realtime import calibrate, run_realtime

OUT = RESULTS / "realtime"
NAMES = ("fixed", "fixed_128", "fixed_128_w10", "latency_only", "resource_aware", "cpu_budget")
SIZES = (1, 2, 4, 8, 16, 32, 64, 96, 128)


def fit(samples: list[tuple[int, float]]) -> tuple[float, float, float]:
    """Least-squares line through the per-size medians: (h, c, R^2)."""
    xs = sorted({size for size, _ in samples})
    ys = [statistics.median(t for size, t in samples if size == x) for x in xs]
    slope, intercept = statistics.linear_regression(xs, ys)
    return intercept, slope, statistics.correlation(xs, ys) ** 2


def drift_corrected(rows: list[dict], h: float, c: float) -> list[dict]:
    """Post-hoc check: re-simulate each run with h and c scaled by its own slowdown.

    slowdown = measured busy time / busy time predicted by the first calibration.
    """
    workloads = {w.name: w for w in standard_workloads()}
    slowdowns, jobs = [], []
    for row in rows:
        batches, events = int(row["batches"]), int(row["completed_events"])
        busy = float(row["mean_service_overhead_ms"]) * batches + c * events
        k = busy / (h * batches + c * events)
        slowdowns.append(k)
        jobs.append(job(workloads[row["workload"]], int(row["seed"]), row["policy"], POLICIES[row["policy"]],
                        {"batch_overhead_ms": h * k, "per_event_service_ms": c * k}))
    records = [
        {"order": int(row["order"]), "workload": row["workload"], "policy": row["policy"],
         "seed": int(row["seed"]), "slowdown": k, "real_p95_ms": float(row["p95_latency_ms"]),
         "corrected_p95_ms": sim["p95_latency_ms"]}
        for row, k, sim in zip(rows, slowdowns, run_jobs(jobs))
    ]
    write_csv(OUT / "drift_corrected.csv", records)
    return records


def report(rows: list[dict], simulated: list[dict]) -> None:
    with (OUT / "calibration_fit.csv").open(encoding="utf-8") as file:
        fitted = next(csv.DictReader(file))
    corrected = group(drift_corrected(rows, float(fitted["h_ms"]), float(fitted["c_ms"])), "workload", "policy")
    real, model = group(rows, "workload", "policy"), group(simulated, "workload", "policy")

    def median(runs: list[dict], metric: str) -> float:
        return statistics.median(float(run[metric]) for run in runs)

    body, comparison = [], []
    for workload in WORKLOAD_NAMES:
        for name in NAMES:
            runs, sims, fixed = real[(workload, name)], model[(workload, name)], corrected[(workload, name)]
            p95 = [float(r["p95_latency_ms"]) for r in runs]
            record = {
                "workload": workload, "policy": name,
                "real_p95_ms": statistics.median(p95), "real_p95_min": min(p95), "real_p95_max": max(p95),
                "simulated_p95_ms": median(sims, "p95_latency_ms"),
                "corrected_p95_ms": median(fixed, "corrected_p95_ms"),
                "max_slowdown": max(r["slowdown"] for r in fixed),
                "real_mean_ms": median(runs, "mean_latency_ms"),
                "simulated_mean_ms": median(sims, "mean_latency_ms"),
                "real_busy": median(runs, "busy_fraction"),
                "simulated_busy": median(sims, "modeled_cpu_utilization"),
                "process_cpu": median(runs, "process_cpu_fraction"),
                "peak_rss_mb": max(float(r["peak_rss_bytes"]) for r in runs) / 1e6,
            }
            comparison.append(record)
            body.append([
                WORKLOAD_NAMES[workload], POLICY_NAMES[name],
                f"{record['real_p95_ms']:.1f}", f"[{min(p95):.1f}; {max(p95):.1f}]",
                f"{record['simulated_p95_ms']:.1f}", f"{record['real_mean_ms']:.1f}",
                f"{100 * record['real_busy']:.1f}", f"{100 * record['process_cpu']:.1f}",
                f"{record['max_slowdown']:.2f}",
            ])
    write_csv(OUT / "comparison.csv", comparison)
    write_table(
        "realtime_table", "llrrrrrrr",
        ["Ачаалал", "Арга", "P95", "[бага; их]", "Загвар", "Дундаж", r"Завгүй \%", r"CPU \%", "Удаашрал"],
        body, groups=len(NAMES),
    )
    plt = plot_style()
    fig, axes = plt.subplots(1, 2, figsize=(10, 4))
    for name in NAMES:
        points = [c for c in comparison if c["policy"] == name]
        style = dict(color=COLORS[name], markersize=7, markeredgecolor="white", label=POLICY_NAMES[name])
        axes[0].plot([c["simulated_p95_ms"] for c in points], [c["real_p95_ms"] for c in points], MARKERS[name], **style)
        axes[1].plot([100 * c["simulated_busy"] for c in points], [100 * c["real_busy"] for c in points], MARKERS[name], **style)
    for which in "xy":
        plain_log(axes[0], (10, 20, 50, 100, 200, 500, 1000, 2000), which)
    for axis, title in zip(axes, ("P95 саатал (мс)", "Боловсруулагчийн завгүй хугацаа (%)")):
        low = min(axis.get_xlim()[0], axis.get_ylim()[0])
        high = max(axis.get_xlim()[1], axis.get_ylim()[1])
        axis.plot([low, high], [low, high], "--", color="#898781", linewidth=1)
        axis.set_title(title, fontsize=10)
        axis.set_xlabel("Калибровк хийсэн симуляц")
        axis.set_ylabel("Бодит хэмжилт")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncols=6, bbox_to_anchor=(0.5, -0.07))
    fig.tight_layout()
    fig.savefig(CHARTS / "realtime.png")
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=5)
    parser.add_argument("--disk", type=Path, default=Path.cwd(), help="directory on a real disk, not tmpfs")
    parser.add_argument("--report-only", action="store_true", help="rebuild table and chart from saved CSV")
    args = parser.parse_args()
    if args.report_only:
        saved = []
        for name in ("raw_runs.csv", "simulated_runs.csv"):
            with (OUT / name).open(encoding="utf-8") as file:
                saved.append(list(csv.DictReader(file)))
        report(*saved)
        return
    seeds = EVAL_SEEDS[: args.seeds]
    with tempfile.TemporaryDirectory(dir=args.disk, prefix=".realtime_") as temp:
        disk = Path(temp)
        before = calibrate(disk, SIZES, 40)
        h, c, r2 = fit(before)
        print(f"calibration: h={h:.3f} ms c={c:.4f} ms R2={r2:.5f}", flush=True)
        config = replace(SimulationConfig(), batch_overhead_ms=h, per_event_service_ms=c)
        plan = [(w, n, s) for s in seeds for w in standard_workloads() for n in NAMES]
        random.Random(2026).shuffle(plan)  # spread machine drift over policies
        rows = []
        for index, (workload, name, seed) in enumerate(plan, 1):
            result = run_realtime(workload, seed, factory(POLICIES[name]), disk, config, name)
            assert result.generated_events == result.completed_events == result.stored_rows
            rows.append({"order": index, **asdict(result)})
            write_csv(OUT / "raw_runs.csv", rows)
            print(f"{index}/{len(plan)} {workload.name} {name} {seed} p95={result.p95_latency_ms:.1f}", flush=True)
        after = calibrate(disk, SIZES, 40)
    h2, c2, r22 = fit(after)
    write_csv(OUT / "calibration.csv", [
        {"phase": phase, "batch_size": size, "service_ms": value}
        for phase, samples in (("before", before), ("after", after)) for size, value in samples
    ])
    write_csv(OUT / "calibration_fit.csv", [
        {"phase": "before", "h_ms": h, "c_ms": c, "r2": r2},
        {"phase": "after", "h_ms": h2, "c_ms": c2, "r2": r22},
    ])
    overrides = {"batch_overhead_ms": h, "per_event_service_ms": c}
    simulated = run_jobs([job(w, s, n, POLICIES[n], overrides) for w in standard_workloads() for n in NAMES for s in seeds])
    write_csv(OUT / "simulated_runs.csv", simulated)
    report(rows, simulated)


if __name__ == "__main__":
    main()
