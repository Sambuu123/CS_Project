"""Wall-clock test of RA-Opt that charges only the CPU part of the batch cost.

The earlier wall-clock study found that most of the per-batch overhead h is
I/O wait (fsync), so RA-Opt, which charges all of h as CPU, waits too long when
the cost is real process CPU. RA-Opt-CPU fits h_cpu + c_cpu*b to per-batch
process CPU time and uses W* with h replaced by h_cpu.

The machine's speed is not fixed (power profile, frequency scaling), so the
capacity is calibrated at the start and the four standard workload shapes are
scaled by capacity / 2018 events/s (the simulator capacity at B = 128). All
policies run interleaved in random order in one session and are compared in
pairs per seed with medians, as in the earlier wall-clock analysis.

Takes about 90 minutes for 10 seeds. Writes results/realtime_cpu/.
"""

from __future__ import annotations

import argparse
import csv
import random
import statistics
import tempfile
from dataclasses import asdict
from pathlib import Path

from common import CHARTS, EVAL_SEEDS, RESULTS, WORKLOAD_NAMES, factory, plot_style, write_csv, write_table
from run_realtime import SIZES, fit
from streambatch import (
    AdaptiveConfig, OptimalWaitController, SimulationConfig, Workload, capacity_per_s, standard_workloads,
)
from streambatch.realtime import calibrate, run_realtime
from streambatch.workloads import RateSegment

OUT = RESULTS / "realtime_cpu"
ALPHAS = (20.0, 50.0)
SIM_CAPACITY = capacity_per_s(2.0, 0.48)
FIXED = {f"fixed_W{w}": {"kind": "fixed", "batch": 128, "wait": float(w)} for w in (2, 5, 10, 20)}
ADAPTIVE = {f"ra_opt{'_cpu' if charge == 'cpu' else ''}_a{a:g}": (a, charge)
            for a in ALPHAS for charge in ("service", "cpu")}
POLICIES = (*FIXED, *ADAPTIVE)
LABELS = {"fixed_W2": "Тогтмол 128/2", "fixed_W5": "Тогтмол 128/5", "fixed_W10": "Тогтмол 128/10",
          "fixed_W20": "Тогтмол 128/20", "ra_opt_a20": "RA-Opt α=20", "ra_opt_cpu_a20": "RA-Opt-CPU α=20",
          "ra_opt_a50": "RA-Opt α=50", "ra_opt_cpu_a50": "RA-Opt-CPU α=50"}
SELECT_SEEDS = 3
STALL_P95_MS = 250.0


class _Tracked(OptimalWaitController):
    """Keeps the last estimates so they can be stored with the run."""

    last: dict[str, float] = {}

    def update(self, snapshot):  # type: ignore[override]
        config = super().update(snapshot)
        _Tracked.last = {"h_hat": self.model.h_ms, "c_hat": self.model.c_ms, "h_cpu_hat": self.cpu_model.h_ms,
                         "c_cpu_hat": self.cpu_model.c_ms, "final_wait_ms": config.max_wait_ms}
        return config


def controller_factory(name: str):
    if name in FIXED:
        return factory(FIXED[name])
    alpha, charge = ADAPTIVE[name]
    return lambda cfg: _Tracked(
        AdaptiveConfig(cfg.initial_batch_size, cfg.initial_max_wait_ms),
        memory_budget_bytes=cfg.memory_budget_bytes, cpu_weight=alpha,
        prior_h_ms=cfg.batch_overhead_ms, prior_c_ms=cfg.per_event_service_ms, charge=charge,
    )


def platform_profile() -> str:
    """ACPI platform profile (e.g. quiet, balanced, performance), recorded per run."""
    try:
        return Path("/sys/firmware/acpi/platform_profile").read_text().strip()
    except OSError:
        return "unknown"


def scaled_workloads(factor: float) -> tuple[Workload, ...]:
    return tuple(Workload(w.name, w.duration_s, tuple(RateSegment(s.start_s, s.end_s, s.rate_per_s * factor)
                                                       for s in w.segments)) for w in standard_workloads())


def per_event(row: dict, resource: str) -> float:
    if resource == "cpu":
        return float(row["process_cpu_ms"]) / int(row["completed_events"])
    return float(row["busy_fraction"]) * float(row["elapsed_ms"]) / int(row["completed_events"])


def cost(row: dict, alpha: float, resource: str) -> float:
    return float(row["mean_latency_ms"]) + alpha * per_event(row, resource)


def median_ci(values: list[float], samples: int = 5000) -> tuple[float, float]:
    rng = random.Random(2026)
    medians = sorted(statistics.median(rng.choices(values, k=len(values))) for _ in range(samples))
    return medians[int(0.025 * samples)], medians[int(0.975 * samples) - 1]


def report(rows: list[dict], seeds: tuple[int, ...]) -> None:
    for row in rows:
        row["seed"] = int(row["seed"])
    profiles = sorted({r.get("profile", "unknown") for r in rows})
    print("platform profiles during the runs:", profiles)
    if len(profiles) > 1:
        print("WARNING: machine speed setting changed during the study; paired comparisons are suspect")
    cells: dict[tuple[str, str], dict[int, dict]] = {}
    for row in rows:
        cells.setdefault((row["workload"], row["policy"]), {})[row["seed"]] = row
    select, evaluate = seeds[:SELECT_SEEDS], seeds[SELECT_SEEDS:]
    stalls = sum(float(r["p95_latency_ms"]) > STALL_P95_MS for r in rows if r["workload"] != "bursty")
    print(f"non-bursty runs with P95 > {STALL_P95_MS:g} ms: {stalls}/{sum(r['workload'] != 'bursty' for r in rows)}")

    records, body = [], []
    for workload in WORKLOAD_NAMES:
        for alpha in ALPHAS:
            for resource in ("cpu", "busy"):
                best = min(FIXED, key=lambda p: statistics.median(
                    cost(cells[(workload, p)][s], alpha, resource) for s in select))
                med = {p: statistics.median(cost(cells[(workload, p)][s], alpha, resource) for s in evaluate)
                       for p in POLICIES}
                record = {"workload": workload, "alpha": alpha, "resource": resource, "best_fixed": best,
                          **{f"j_{p}": med[p] for p in POLICIES}}
                for ours, other in ((f"ra_opt_cpu_a{alpha:g}", f"ra_opt_a{alpha:g}"),
                                    (f"ra_opt_cpu_a{alpha:g}", best)):
                    diffs = [cost(cells[(workload, ours)][s], alpha, resource)
                             - cost(cells[(workload, other)][s], alpha, resource) for s in evaluate]
                    low, high = median_ci(diffs)
                    key = "vs_ra_opt" if other.startswith("ra_opt") else "vs_fixed"
                    record.update({f"{key}_median": statistics.median(diffs), f"{key}_low": low,
                                   f"{key}_high": high, f"{key}_wins": sum(d < 0 for d in diffs)})
                records.append(record)
                if resource == "cpu":
                    def fmt(key: str) -> str:
                        star = "" if record[f"{key}_low"] < 0 < record[f"{key}_high"] else "*"
                        return f'{record[f"{key}_median"]:+.2f}{star} ({record[f"{key}_wins"]}/{len(evaluate)})'
                    body.append([WORKLOAD_NAMES[workload], f"{alpha:g}",
                                 f'{med[f"ra_opt_a{alpha:g}"]:.2f}', f'{med[f"ra_opt_cpu_a{alpha:g}"]:.2f}',
                                 f'{med[best]:.2f}', best.removeprefix("fixed_W"),
                                 fmt("vs_ra_opt"), fmt("vs_fixed")])
    write_csv(OUT / "comparison.csv", records)
    write_table("realtime_cpu_table", "llrrrrrr",
                ["Ачаалал", r"$\alpha$", "RA-Opt", "RA-Opt-CPU", "Шилдэг тогтмол", "$W$",
                 "CPU − RA-Opt", "CPU − тогтмол"], body, groups=len(ALPHAS))
    for r in records:
        print(f'{r["workload"]:11} a={r["alpha"]:<3g} {r["resource"]:4} RA-Opt {r[f"j_ra_opt_a{r["alpha"]:g}"]:7.2f} '
              f'RA-Opt-CPU {r[f"j_ra_opt_cpu_a{r["alpha"]:g}"]:7.2f} best fixed {r["best_fixed"]:>9} '
              f'{r[f"j_{r["best_fixed"]}"]:7.2f} | vs RA-Opt {r["vs_ra_opt_median"]:+.2f} '
              f'[{r["vs_ra_opt_low"]:+.2f},{r["vs_ra_opt_high"]:+.2f}] {r["vs_ra_opt_wins"]}/{len(evaluate)} '
              f'| vs fixed {r["vs_fixed_median"]:+.2f} [{r["vs_fixed_low"]:+.2f},{r["vs_fixed_high"]:+.2f}] '
              f'{r["vs_fixed_wins"]}/{len(evaluate)}')

    overview = []
    for (workload, policy), runs in sorted(cells.items()):
        values = list(runs.values())
        overview.append({
            "workload": workload, "policy": policy,
            "mean_ms": statistics.median(float(r["mean_latency_ms"]) for r in values),
            "p95_ms": statistics.median(float(r["p95_latency_ms"]) for r in values),
            "cpu_ms_per_event": statistics.median(per_event(r, "cpu") for r in values),
            "busy_ms_per_event": statistics.median(per_event(r, "busy") for r in values),
            **{key: statistics.median(float(r[key]) for r in values) if values[0].get(key) not in ("", None)
               else "" for key in ("final_wait_ms", "h_hat", "h_cpu_hat", "c_hat")},
        })
    write_csv(OUT / "overview.csv", overview)

    plt = plot_style()
    fig, axes = plt.subplots(1, 4, figsize=(11, 3.2))
    colors = {"fixed_W2": "#c3c2b7", "fixed_W5": "#a3a299", "fixed_W10": "#eb6834", "fixed_W20": "#52514e",
              "ra_opt_a20": "#1baf7a", "ra_opt_cpu_a20": "#4a3aa7", "ra_opt_a50": "#2a78d6",
              "ra_opt_cpu_a50": "#d4a017"}
    for axis, workload in zip(axes, WORKLOAD_NAMES):
        points = {o["policy"]: o for o in overview if o["workload"] == workload}
        line = sorted((points[p]["cpu_ms_per_event"], points[p]["mean_ms"]) for p in FIXED)
        axis.plot(*zip(*line), color="#c3c2b7", linewidth=1, zorder=1)
        for policy in POLICIES:
            axis.scatter(points[policy]["cpu_ms_per_event"], points[policy]["mean_ms"], color=colors[policy],
                         s=30, zorder=3, label=LABELS[policy], marker="o" if policy in FIXED else "D")
        axis.set_title(WORKLOAD_NAMES[workload], fontsize=10)
        axis.set_xlabel("Процессын CPU / бичлэг (мс)")
    axes[0].set_ylabel("Дундаж саатал (мс), медиан")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncols=4, bbox_to_anchor=(0.5, -0.16), fontsize=8)
    fig.tight_layout()
    fig.savefig(CHARTS / "realtime_cpu.png")
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--disk", type=Path, default=Path.cwd(), help="directory on a real disk, not tmpfs")
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    seeds = EVAL_SEEDS[: args.seeds]
    OUT.mkdir(parents=True, exist_ok=True)
    if args.report_only:
        with (OUT / "raw_runs.csv").open(encoding="utf-8") as file:
            report(list(csv.DictReader(file)), seeds)
        return
    calibration = []
    with tempfile.TemporaryDirectory(dir=args.disk, prefix=".realtime_") as temp:
        disk = Path(temp)
        for phase in ("before", "after"):
            if phase == "after":
                rows = []
                plan = [(w, n, s) for s in seeds for w in workloads for n in POLICIES]
                random.Random(2028).shuffle(plan)
                for index, (workload, name, seed) in enumerate(plan, 1):
                    _Tracked.last = {}
                    result = run_realtime(workload, seed, controller_factory(name), disk, SimulationConfig(), name)
                    assert result.generated_events == result.completed_events == result.stored_rows
                    rows.append({"order": index, "scale": factor, "profile": platform_profile(), **asdict(result),
                                 **{k: "" for k in ("h_hat", "c_hat", "h_cpu_hat", "c_cpu_hat", "final_wait_ms")},
                                 **_Tracked.last})
                    write_csv(OUT / "raw_runs.csv", rows)
                    print(f"{index}/{len(plan)} {workload.name} {name} {seed} mean={result.mean_latency_ms:.1f} "
                          f"p95={result.p95_latency_ms:.1f}", flush=True)
            cpu: list[tuple[int, float]] = []
            service = calibrate(disk, SIZES, 40, cpu)
            (h, c, r2), (h_cpu, c_cpu, r2_cpu) = fit(service), fit(cpu)
            calibration.append({"phase": phase, "profile": platform_profile(), "h_ms": h, "c_ms": c, "r2": r2,
                                "h_cpu_ms": h_cpu, "c_cpu_ms": c_cpu, "r2_cpu": r2_cpu})
            print(calibration[-1], flush=True)
            if phase == "before":
                factor = capacity_per_s(h, c) / SIM_CAPACITY
                workloads = scaled_workloads(factor)
                print(f"workload scale {factor:.3f}", flush=True)
    write_csv(OUT / "calibration_fit.csv", calibration)
    with (OUT / "raw_runs.csv").open(encoding="utf-8") as file:
        report(list(csv.DictReader(file)), seeds)


if __name__ == "__main__":
    main()
