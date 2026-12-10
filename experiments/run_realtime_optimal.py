"""Wall-clock study of RA-Opt on real batch work (JSON parse, hash, SQLite commit).

Policies: RA-Opt (alpha 20, 50), RA-CPU and fixed B=128 with W in {2, 5, 10, 20} ms.
Runs are shuffled so machine drift spreads over policies; the same seed gives
the same arrivals, so policies are compared in pairs per seed.

Cost per event, as in the RA-Opt chapter: J = mean latency + alpha * CPU ms per
event, computed twice: with the processor busy time (what the model calls CPU)
and with the real process CPU time (time.process_time()).

The best fixed W is chosen on the first SELECT_SEEDS seeds and reported on the
rest, so the comparison is out of sample. Takes about 75 minutes for 10 seeds.
Writes results/realtime_optimal/; does not touch results/realtime/.
"""

from __future__ import annotations

import argparse
import csv
import random
import statistics
import tempfile
from dataclasses import asdict, replace
from pathlib import Path

from common import (
    CHARTS, EVAL_SEEDS, POLICIES, RESULTS, WORKLOAD_NAMES, bootstrap_ci, factory, group, job,
    plot_style, run_jobs, write_csv, write_table,
)
from run_realtime import SIZES, fit
from streambatch import AdaptiveConfig, OptimalWaitController, SimulationConfig, standard_workloads
from streambatch.realtime import calibrate, run_realtime

OUT = RESULTS / "realtime_optimal"
ALPHAS = (20.0, 50.0)
FIXED = {f"fixed_W{w}": {"kind": "fixed", "batch": 128, "wait": float(w)} for w in (2, 5, 10, 20)}
ADAPTIVE = {f"ra_opt_a{a:g}": {"kind": "ra_opt", "cpu_weight": a} for a in ALPHAS}
ADAPTIVE["cpu_budget"] = POLICIES["cpu_budget"]
SPECS = {**FIXED, **ADAPTIVE}
LABELS = {
    "fixed_W2": "Тогтмол 128/2", "fixed_W5": "Тогтмол 128/5", "fixed_W10": "Тогтмол 128/10",
    "fixed_W20": "Тогтмол 128/20", "ra_opt_a20": r"RA-Opt $\alpha=20$",
    "ra_opt_a50": r"RA-Opt $\alpha=50$", "cpu_budget": "RA-CPU",
}
SELECT_SEEDS = 3


class _Tracked(OptimalWaitController):
    """Keeps the last estimates so they can be stored with the run."""

    last: dict[str, float] = {}

    def update(self, snapshot):  # type: ignore[override]
        config = super().update(snapshot)
        _Tracked.last = {"rate_hat": self.model.rate_per_ms or 0.0, "h_hat": self.model.h_ms,
                         "c_hat": self.model.c_ms, "final_wait_ms": config.max_wait_ms}
        return config


def controller_factory(name: str):
    spec = SPECS[name]
    if spec["kind"] != "ra_opt":
        return factory(spec)
    return lambda cfg: _Tracked(
        AdaptiveConfig(cfg.initial_batch_size, cfg.initial_max_wait_ms),
        memory_budget_bytes=cfg.memory_budget_bytes, cpu_weight=float(spec["cpu_weight"]),
        prior_h_ms=cfg.batch_overhead_ms, prior_c_ms=cfg.per_event_service_ms,
    )


def busy_per_event(row: dict) -> float:
    return float(row["busy_fraction"]) * float(row["elapsed_ms"]) / int(row["completed_events"])


def cpu_per_event(row: dict) -> float:
    return float(row["process_cpu_ms"]) / int(row["completed_events"])


def cost(row: dict, alpha: float, resource: str) -> float:
    per_event = busy_per_event(row) if resource == "busy" else cpu_per_event(row)
    return float(row["mean_latency_ms"]) + alpha * per_event


def report(rows: list[dict], seeds: tuple[int, ...]) -> None:
    for row in rows:
        row["seed"] = int(row["seed"])
    select, evaluate = seeds[:SELECT_SEEDS], seeds[SELECT_SEEDS:]
    cells = group(rows, "workload", "policy")

    def at(workload: str, policy: str, chosen: tuple[int, ...]) -> dict[int, dict]:
        return {r["seed"]: r for r in cells[(workload, policy)] if r["seed"] in chosen}

    records, body = [], []
    for workload in WORKLOAD_NAMES:
        for alpha in ALPHAS:
            for resource in ("busy", "cpu"):
                best = min(FIXED, key=lambda p: statistics.fmean(
                    cost(r, alpha, resource) for r in at(workload, p, select).values()))
                opt = at(workload, f"ra_opt_a{alpha:g}", evaluate)
                fixed = at(workload, best, evaluate)
                ra_cpu = at(workload, "cpu_budget", evaluate)
                diffs = [cost(opt[s], alpha, resource) - cost(fixed[s], alpha, resource) for s in evaluate]
                low, high = bootstrap_ci(diffs)
                j = {name: statistics.fmean(cost(r, alpha, resource) for r in runs.values())
                     for name, runs in (("opt", opt), ("fixed", fixed), ("ra_cpu", ra_cpu))}
                # hindsight: best fixed W on the evaluation seeds themselves
                hindsight = min(statistics.fmean(cost(r, alpha, resource) for r in at(workload, p, evaluate).values())
                                for p in FIXED)
                records.append({
                    "workload": workload, "alpha": alpha, "resource": resource, "best_fixed": best,
                    "j_ra_opt": j["opt"], "j_best_fixed": j["fixed"], "j_cpu_budget": j["ra_cpu"],
                    "j_hindsight_fixed": hindsight, "diff_vs_fixed": statistics.fmean(diffs),
                    "ci_low": low, "ci_high": high,
                    "p95_ra_opt": statistics.median(float(r["p95_latency_ms"]) for r in opt.values()),
                    "p95_best_fixed": statistics.median(float(r["p95_latency_ms"]) for r in fixed.values()),
                })
                body.append([
                    WORKLOAD_NAMES[workload], f"{alpha:g}", "завгүй" if resource == "busy" else "CPU",
                    f'{j["opt"]:.2f}', f'{j["fixed"]:.2f}', best.removeprefix("fixed_W"),
                    f'{j["ra_cpu"]:.2f}',
                    f'{statistics.fmean(diffs):+.2f} [{low:+.2f}; {high:+.2f}]',
                ])
    write_csv(OUT / "comparison.csv", records)
    write_table(
        "realtime_optimal_table", "lllrrrrr",
        ["Ачаалал", r"$\alpha$", "Нөөц", "RA-Opt", "Шилдэг тогтмол", "$W$", "RA-CPU", r"Ялгаа (95\% ИИ)"],
        body, groups=2 * len(ALPHAS),
    )
    for r in records:
        print(f'{r["workload"]:11} a={r["alpha"]:<3g} {r["resource"]:4} RA-Opt {r["j_ra_opt"]:8.2f} '
              f'fixed({r["best_fixed"]:>9}) {r["j_best_fixed"]:8.2f} hindsight {r["j_hindsight_fixed"]:8.2f} '
              f'RA-CPU {r["j_cpu_budget"]:8.2f} diff {r["diff_vs_fixed"]:+.2f} [{r["ci_low"]:+.2f},{r["ci_high"]:+.2f}]')

    # Per-policy medians over all seeds for a compact overview and a figure.
    overview = []
    for (workload, policy), runs in cells.items():
        overview.append({
            "workload": workload, "policy": policy,
            "mean_ms": statistics.median(float(r["mean_latency_ms"]) for r in runs),
            "p95_ms": statistics.median(float(r["p95_latency_ms"]) for r in runs),
            "busy_ms_per_event": statistics.median(busy_per_event(r) for r in runs),
            "cpu_ms_per_event": statistics.median(cpu_per_event(r) for r in runs),
            "final_wait_ms": statistics.median(float(r.get("final_wait_ms") or "nan") for r in runs),
            "h_hat": statistics.median(float(r.get("h_hat") or "nan") for r in runs),
            "c_hat": statistics.median(float(r.get("c_hat") or "nan") for r in runs),
        })
    write_csv(OUT / "overview.csv", overview)

    plt = plot_style()
    fig, axes = plt.subplots(1, 4, figsize=(11, 3.2), sharey=False)
    colors = {"fixed_W2": "#c3c2b7", "fixed_W5": "#a3a299", "fixed_W10": "#eb6834", "fixed_W20": "#52514e",
              "ra_opt_a20": "#1baf7a", "ra_opt_a50": "#2a78d6", "cpu_budget": "#4a3aa7"}
    for axis, workload in zip(axes, WORKLOAD_NAMES):
        fixed_points = sorted((o["busy_ms_per_event"], o["mean_ms"]) for o in overview
                              if o["workload"] == workload and o["policy"] in FIXED)
        axis.plot(*zip(*fixed_points), color="#c3c2b7", linewidth=1, zorder=1)
        for o in overview:
            if o["workload"] == workload:
                axis.scatter(o["busy_ms_per_event"], o["mean_ms"], color=colors[o["policy"]], s=28, zorder=3,
                             label=LABELS[o["policy"]].replace("$\\alpha=", "α=").replace("$", ""))
        axis.set_title(WORKLOAD_NAMES[workload], fontsize=10)
        axis.set_xlabel("Завгүй хугацаа / бичлэг (мс)")
    axes[0].set_ylabel("Дундаж саатал (мс)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncols=7, bbox_to_anchor=(0.5, -0.1), fontsize=8)
    fig.tight_layout()
    fig.savefig(CHARTS / "realtime_optimal.png")
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--disk", type=Path, default=Path.cwd(), help="directory on a real disk, not tmpfs")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--seed-offset", type=int, default=0, help="skip this many evaluation seeds")
    parser.add_argument("--out", type=Path, default=None, help="output directory (default results/realtime_optimal)")
    args = parser.parse_args()
    global OUT
    if args.out is not None:
        OUT = args.out
    seeds = EVAL_SEEDS[args.seed_offset : args.seed_offset + args.seeds]
    OUT.mkdir(parents=True, exist_ok=True)
    if args.report_only:
        with (OUT / "raw_runs.csv").open(encoding="utf-8") as file:
            report(list(csv.DictReader(file)), seeds)
        return
    with tempfile.TemporaryDirectory(dir=args.disk, prefix=".realtime_") as temp:
        disk = Path(temp)
        before = calibrate(disk, SIZES, 40)
        h, c, r2 = fit(before)
        print(f"calibration: h={h:.3f} ms c={c:.4f} ms R2={r2:.5f}", flush=True)
        # Controllers start from the simulator's priors, not the calibration,
        # so RA-Opt has to learn h and c itself.
        config = SimulationConfig()
        plan = [(w, n, s) for s in seeds for w in standard_workloads() for n in SPECS]
        random.Random(2027).shuffle(plan)
        rows = []
        for index, (workload, name, seed) in enumerate(plan, 1):
            _Tracked.last = {}
            result = run_realtime(workload, seed, controller_factory(name), disk, config, name)
            assert result.generated_events == result.completed_events == result.stored_rows
            rows.append({"order": index, **asdict(result), **_Tracked.last})
            write_csv(OUT / "raw_runs.csv", [{**{k: "" for k in ("rate_hat", "h_hat", "c_hat", "final_wait_ms")}, **r}
                                             for r in rows])
            print(f"{index}/{len(plan)} {workload.name} {name} {seed} mean={result.mean_latency_ms:.1f} "
                  f"p95={result.p95_latency_ms:.1f}", flush=True)
        after = calibrate(disk, SIZES, 40)
    h2, c2, r22 = fit(after)
    write_csv(OUT / "calibration_fit.csv", [
        {"phase": "before", "h_ms": h, "c_ms": c, "r2": r2},
        {"phase": "after", "h_ms": h2, "c_ms": c2, "r2": r22},
    ])
    print(f"calibration after: h={h2:.3f} ms c={c2:.4f} ms R2={r22:.5f}")
    # Same arrivals in the simulator with the calibrated constants, for model error.
    overrides = {"batch_overhead_ms": h, "per_event_service_ms": c}
    simulated = run_jobs([job(w, s, n, SPECS[n], overrides) for w in standard_workloads() for n in SPECS for s in seeds])
    write_csv(OUT / "simulated_runs.csv", simulated)
    with (OUT / "raw_runs.csv").open(encoding="utf-8") as file:
        report(list(csv.DictReader(file)), seeds)


if __name__ == "__main__":
    main()
