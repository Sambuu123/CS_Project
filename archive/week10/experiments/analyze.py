"""Summarize repeated experiment CSVs and create measured comparison figures."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
import statistics

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


METRICS = {
    "throughput_events_sec": ("Throughput comparison", "Throughput (events/s)"),
    "average_latency_ms": ("Average latency comparison", "Average latency (ms)"),
    "p95_latency_ms": ("P95 latency comparison", "P95 latency (ms)"),
    "mean_cpu_pct": ("CPU utilization comparison", "Process CPU utilization (%)"),
    "mean_process_memory_mb": ("Process memory comparison", "Mean process RSS (MB)"),
    "mean_system_cpu_pct": ("System CPU utilization comparison", "System CPU utilization (%)"),
    "mean_system_memory_pct": ("System memory utilization comparison", "System memory utilization (%)"),
}


def read_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def number(value: str | None) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


def label(row: dict) -> str:
    if row["algorithm"] == "fixed":
        return f"Fixed-{int(float(row['fixed_batch_size']))}"
    return row["algorithm"].capitalize()


def summarize(raw: list[dict]) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for row in raw:
        key = (row["scenario"], row["algorithm"], row["fixed_batch_size"])
        groups.setdefault(key, []).append(row)
    result = []
    for (scenario, algorithm, fixed_size), rows in groups.items():
        out = {"scenario": scenario, "algorithm": algorithm,
               "fixed_batch_size": fixed_size or "", "configuration": label(rows[0]),
               "repeat_count": len(rows)}
        for metric in METRICS:
            values = [number(row.get(metric)) for row in rows]
            values = [value for value in values if value is not None]
            out[f"{metric}_mean"] = statistics.fmean(values) if values else ""
            out[f"{metric}_std"] = statistics.stdev(values) if len(values) > 1 else ""
        durations = [number(row.get("target_duration_sec")) for row in rows]
        durations = [value for value in durations if value is not None]
        out["target_duration_sec"] = statistics.fmean(durations) if durations else ""
        result.append(out)
    # Contextual percentage deltas use the best observed fixed baseline for
    # that metric in the same scenario; baseline configuration is recorded.
    for scenario in {row["scenario"] for row in result}:
        scenario_rows = [row for row in result if row["scenario"] == scenario]
        fixed_10 = next((row for row in scenario_rows if row["algorithm"] == "fixed"
                         and row["fixed_batch_size"] == "10"), None)
        for metric in METRICS:
            if fixed_10 and fixed_10[f"{metric}_mean"] != "":
                reference = fixed_10[f"{metric}_mean"]
                for row in scenario_rows:
                    if row["algorithm"] != "fixed" and row[f"{metric}_mean"] != "":
                        row[f"{metric}_delta_pct_vs_fixed_10"] = (
                            (row[f"{metric}_mean"] - reference) / abs(reference) * 100
                            if reference else "")
            fixed = [row for row in scenario_rows if row["algorithm"] == "fixed"
                     and row[f"{metric}_mean"] != ""]
            if not fixed:
                continue
            minimize = "latency" in metric or "cpu" in metric or "memory" in metric
            baseline = min(fixed, key=lambda row: row[f"{metric}_mean"]) if minimize else max(
                fixed, key=lambda row: row[f"{metric}_mean"])
            baseline_value = baseline[f"{metric}_mean"]
            for row in scenario_rows:
                if row["algorithm"] == "fixed" or row[f"{metric}_mean"] == "":
                    continue
                row[f"{metric}_delta_pct_vs_best_fixed"] = (
                    (row[f"{metric}_mean"] - baseline_value) / abs(baseline_value) * 100
                    if baseline_value else "")
                row[f"{metric}_best_fixed_baseline"] = baseline["configuration"]
    return result


def write_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def create_figures(raw: list[dict], timeseries: list[dict], outdir: Path) -> list[Path]:
    outdir.mkdir(parents=True, exist_ok=True)
    output = []
    scenarios = sorted({row["scenario"] for row in raw})
    for scenario in scenarios:
        subset = [row for row in raw if row["scenario"] == scenario]
        configurations = list(dict.fromkeys(label(row) for row in subset))
        duration = number(subset[0].get("target_duration_sec")) or 0
        repeats = max(sum(label(r) == name for r in subset) for name in configurations)
        for metric, (title, ylabel) in METRICS.items():
            grouped = {}
            for row in subset:
                value = number(row.get(metric))
                if value is not None:
                    grouped.setdefault(label(row), []).append(value)
            means = [statistics.fmean(grouped.get(name, [0])) for name in configurations]
            errors = [statistics.stdev(grouped[name]) if len(grouped.get(name, [])) > 1 else 0
                      for name in configurations]
            fig, ax = plt.subplots(figsize=(9, 5))
            ax.bar(configurations, means, yerr=errors, capsize=3, color="#3b82a0")
            ax.set_title(f"{title} — {scenario.title()} workload")
            ax.set_ylabel(ylabel)
            ax.set_xlabel("Batching configuration")
            ax.grid(axis="y", alpha=.25)
            ax.tick_params(axis="x", rotation=35)
            ax.text(.99, .98, f"Target duration: {duration:g} s | repeats/config: {repeats}",
                    transform=ax.transAxes, ha="right", va="top", fontsize=8)
            fig.tight_layout()
            path = outdir / f"{metric}_{scenario}.png"
            fig.savefig(path, dpi=150)
            plt.close(fig)
            output.append(path)

        ts = [row for row in timeseries if row["scenario"] == scenario]
        for column, title, ylabel in (("queue_length", "Queue length over time", "Queue length (events)"),
                                      ("batch_size", "Batch size over time", "Batch size (events/batch)")):
            grouped: dict[tuple, list[tuple[float, float]]] = {}
            for row in ts:
                value = number(row.get(column))
                if value is None:
                    continue
                key = (label(row), round(float(row["timestamp_sec"]) * 10) / 10)
                grouped.setdefault(key, []).append((float(row["timestamp_sec"]), value))
            fig, ax = plt.subplots(figsize=(9, 5))
            for name in configurations:
                points = [(t, statistics.fmean(v for _, v in values))
                          for (config, t), values in grouped.items() if config == name]
                points.sort()
                if points:
                    ax.plot([p[0] for p in points], [p[1] for p in points], label=name, linewidth=1.2)
            ax.set_title(f"{title} — {scenario.title()} workload")
            ax.set_xlabel("Elapsed time (s)")
            ax.set_ylabel(ylabel)
            ax.grid(alpha=.25)
            ax.legend(title="Configuration", fontsize=8)
            ax.text(.99, .98, f"Target duration: {duration:g} s | repeats/config: {repeats}",
                    transform=ax.transAxes, ha="right", va="top", fontsize=8)
            fig.tight_layout()
            path = outdir / f"{column}_{scenario}.png"
            fig.savefig(path, dpi=150)
            plt.close(fig)
            output.append(path)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=Path("results"))
    parser.add_argument("--outdir", type=Path, default=Path("results/graphs"))
    args = parser.parse_args()
    raw = read_csv(args.results / "raw_results.csv")
    timeline = read_csv(args.results / "timeseries.csv")
    summary = summarize(raw)
    write_csv(summary, args.results / "analysis_summary.csv")
    plots = create_figures(raw, timeline, args.outdir)
    print(f"Wrote {len(summary)} summary rows and {len(plots)} figures to {args.outdir}")


if __name__ == "__main__":
    main()
