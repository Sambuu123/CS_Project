"""Admission control under overload (pre-registered evaluation).

Metric: on-time rate = events finished within 250 ms / ALL generated events, so
an event that is turned away counts as a miss. 24 cells: four cost settings x
six scenarios. One of the scenarios replays the request rate of the NASA web
server on 13 July 1995. Every policy runs on RA-Opt with the batch cap at 128
except the ``fixed5`` ablation (constant W = 5 ms). RA-Opt's and RA-Adm's
priors (2, 0.48) are wrong in three of the four cost settings.

Fixed before running on EVAL data (seeds 301-330, never used before); only the
margin (0.85) and the guard were chosen on DEV_SEEDS with ``--dev``. Accepted if
  1. mean on-time rate over the cells is higher than with no admission control
     and than every single fixed queue cap;
  2. in every cell it is at most 2 points below the best cap chosen in
     hindsight for that cell;
  3. in the four cells without overload ("steady") it rejects < 0.5%.

Writes results/admission/, a thesis table and a chart; takes a few minutes.
"""

from __future__ import annotations

import argparse
import statistics
from pathlib import Path

from common import CHARTS, DEV_SEEDS, RESULTS, bootstrap_ci, group, job, plot_style, run_jobs, write_csv, write_table
from run_generalization import COSTS
from streambatch import Workload, capacity_per_s, standard_workloads, trace_workload
from streambatch.workloads import RateSegment

OUT = RESULTS / "admission"
SEEDS = tuple(range(301, 331))
TRACE = Path("data/nasa_jul1995_per_minute.csv")
SIM_CAPACITY = capacity_per_s(2.0, 0.48)
RA_OPT = {"kind": "ra_opt", "batch": 128, "cpu_weight": 20.0, "prior_h_ms": 2.0, "prior_c_ms": 0.48}
CAPS = (50, 100, 200, 300, 400)
POLICIES = {
    "none": RA_OPT,
    **{f"cap_{k}": {**RA_OPT, "admission": ("cap", k)} for k in CAPS},
    "expired": {**RA_OPT, "admission": ("expired",)},
    "early": {**RA_OPT, "admission": ("early",)},
    "ra_adm": {**RA_OPT, "admission": ("ra_adm",)},
    "ra_adm_noguard": {**RA_OPT, "admission": ("ra_adm_noguard",)},
    "fixed5_ra_adm": {"kind": "fixed", "batch": 128, "wait": 5.0, "admission": ("ra_adm",)},
}
LABELS = {"none": "Хяналтгүй", **{f"cap_{k}": f"Дарааллын хязгаар {k}" for k in CAPS},
          "expired": "Хугацаа хэтэрснийг хаях", "early": "Эрт хаях (Nexus)", "ra_adm": "RA-Adm",
          "ra_adm_noguard": "RA-Adm, хамгаалалтгүй",
          "fixed5_ra_adm": "RA-Adm, W=5 мс"}
SCENARIOS = {"steady": "Тогтвортой", "burst": "Огцом", "contention": "Шаталсан + CPU өрсөлдөөн",
             "flash": "Огцом оргил", "noise": "Огцом + шуугиан", "nasa_13": "NASA, бодит урсгал"}


def scale(workload: Workload, capacity: float, name: str) -> Workload:
    factor = capacity / SIM_CAPACITY
    return Workload(name, workload.duration_s, tuple(
        RateSegment(s.start_s, s.end_s, s.rate_per_s * factor) for s in workload.segments))


def scenarios(capacity: float) -> list[tuple[Workload, dict[str, object]]]:
    base = {w.name: w for w in standard_workloads()}
    flash = Workload("flash", 15.0, (RateSegment(0, 6, 0.4 * capacity), RateSegment(6, 7.5, 2.0 * capacity),
                                     RateSegment(7.5, 15, 0.4 * capacity)))
    return [
        (scale(base["steady"], capacity, "steady"), {}),
        (scale(base["bursty"], capacity, "burst"), {}),
        (scale(base["step"], capacity, "contention"), {"slowdowns": ((5000.0, 12000.0, 1.6),)}),
        (flash, {}),
        (scale(base["bursty"], capacity, "noise"), {"service_noise_sigma": 0.3, "stall_probability": 0.002}),
        (trace_workload(TRACE, 13, capacity), {}),
    ]


def on_time(row: dict) -> float:
    return int(row["completed_events"]) * (1 - float(row["deadline_violation_rate"])) / int(row["generated_events"])


def rejected(row: dict) -> float:
    return 1 - int(row["completed_events"]) / int(row["generated_events"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dev", action="store_true", help="margin check on DEV_SEEDS; writes nothing")
    args = parser.parse_args()
    seeds = DEV_SEEDS if args.dev else SEEDS
    policies = dict(POLICIES)
    if args.dev:
        policies |= {f"{k}_{m}": {**RA_OPT, "admission": (k, m)} for k in ("ra_adm", "early") for m in (0.8, 0.85, 0.9, 0.95, 1.0)}
    jobs = []
    for cost_name, (h, c) in COSTS.items():
        costs = {"batch_overhead_ms": h, "per_event_service_ms": c}
        for workload, extra in scenarios(capacity_per_s(h, c)):
            jobs += [job(workload, seed, name, spec, {**costs, **extra}, cost=cost_name)
                     for name, spec in policies.items() for seed in seeds]
    rows = run_jobs(jobs)
    for row in rows:
        row["on_time"], row["rejected"] = on_time(row), rejected(row)

    cells = group(rows, "cost", "workload", "policy")
    keys = list(dict.fromkeys((k[0], k[1]) for k in cells))
    summary = []
    for cost_name, workload in keys:
        for name in policies:
            runs = cells[(cost_name, workload, name)]
            summary.append({"cost": cost_name, "workload": workload, "policy": name,
                            "on_time": statistics.fmean(r["on_time"] for r in runs),
                            "rejected": statistics.fmean(r["rejected"] for r in runs),
                            "p95_ms": statistics.fmean(r["p95_latency_ms"] for r in runs),
                            "peak_queue": statistics.fmean(r["peak_queue_length"] for r in runs)})
    value = {(s["cost"], s["workload"], s["policy"]): s for s in summary}
    best_cap = {k: max(value[(*k, f"cap_{c}")]["on_time"] for c in CAPS) for k in keys}
    overall = []
    for name in policies:
        rates = [value[(*k, name)]["on_time"] for k in keys]
        gaps = [best_cap[k] - value[(*k, name)]["on_time"] for k in keys]
        overall.append({"policy": name, "mean_on_time": statistics.fmean(rates), "min_on_time": min(rates),
                        "mean_gap_to_best_cap": statistics.fmean(gaps), "max_gap_to_best_cap": max(gaps)})
    for o in overall:
        print(f'{o["policy"]:14} mean {100 * o["mean_on_time"]:5.1f}% min {100 * o["min_on_time"]:5.1f}% '
              f'gap to best cap: mean {100 * o["mean_gap_to_best_cap"]:+5.1f} max {100 * o["max_gap_to_best_cap"]:+5.1f}')
    for k in keys:
        print(f"{k[0]:15}{k[1]:11}", " ".join(f'{n}={100 * value[(*k, n)]["on_time"]:.1f}' for n in policies))
    if args.dev:
        return

    write_csv(OUT / "raw_runs.csv", rows)
    write_csv(OUT / "summary.csv", summary)
    write_csv(OUT / "overall.csv", overall)
    paired = []
    ours = {k: {r["seed"]: r["on_time"] for r in cells[(*k, "ra_adm")]} for k in keys}
    for name in policies:
        if name == "ra_adm":
            continue
        # average over cells first: cells of one seed are not independent runs
        diffs = [statistics.fmean(ours[k][s] - {r["seed"]: r["on_time"] for r in cells[(*k, name)]}[s] for k in keys)
                 for s in seeds]
        low, high = bootstrap_ci(diffs)
        paired.append({"other": name, "ra_adm_minus_other": statistics.fmean(diffs), "ci_low": low, "ci_high": high})
    write_csv(OUT / "paired.csv", paired)

    by = {o["policy"]: o for o in overall}
    mine = by["ra_adm"]
    c1 = all(mine["mean_on_time"] > by[n]["mean_on_time"] for n in ("none", *(f"cap_{c}" for c in CAPS)))
    c2 = mine["max_gap_to_best_cap"] <= 0.02
    c3 = all(value[(c, "steady", "ra_adm")]["rejected"] < 0.005 for c in COSTS)
    write_csv(OUT / "verdict.csv", [{"better_mean": c1, "within_2_points_of_best_cap": c2,
                                     "no_rejects_without_overload": c3, "accepted": c1 and c2 and c3}])
    print("verdict:", c1, c2, c3)

    write_table("admission_table", "lrrrr",
                ["Арга", r"Дундаж, \%", r"Хамгийн муу, \%", "Зөрүү, дундаж", "Зөрүү, муу"],
                [[LABELS[o["policy"]], f'{100 * o["mean_on_time"]:.1f}', f'{100 * o["min_on_time"]:.1f}',
                  f'{100 * o["mean_gap_to_best_cap"]:+.1f}', f'{100 * o["max_gap_to_best_cap"]:+.1f}'] for o in overall])
    shown = ("none", "cap_100", "cap_300", "early", "ra_adm")
    write_table("admission_cells_table", "l" + "r" * (len(shown) + 2),
                ["Нөхцөл", *(LABELS[n].replace("Дарааллын хязгаар", "Хязгаар") for n in shown), "Татгалзсан", "P95, мс"],
                [[SCENARIOS[w], *(f'{100 * statistics.fmean(value[(c, w, n)]["on_time"] for c in COSTS):.1f}' for n in shown),
                  f'{100 * statistics.fmean(value[(c, w, "ra_adm")]["rejected"] for c in COSTS):.1f}',
                  f'{statistics.fmean(value[(c, w, "ra_adm")]["p95_ms"] for c in COSTS):.0f}'] for w in SCENARIOS])

    plt = plot_style()
    fig, axis = plt.subplots(figsize=(7.5, 3.4))
    colors = {"none": "#c3c2b7", "cap_100": "#a3a299", "cap_300": "#eb6834", "early": "#2a78d6", "ra_adm": "#4a3aa7"}
    for i, name in enumerate(shown):
        ys = [100 * statistics.fmean(value[(c, w, name)]["on_time"] for c in COSTS) for w in SCENARIOS]
        axis.bar([x + (i - 2) * 0.16 for x in range(len(SCENARIOS))], ys, 0.15, color=colors[name], label=LABELS[name])
    axis.set_xticks(range(len(SCENARIOS)), [s.replace(" + ", "\n+ ").replace(", ", ",\n") for s in SCENARIOS.values()], fontsize=8)
    axis.set_ylabel("250 мс-т амжсан, % (бүх ирсэн бичлэгээс)")
    axis.set_ylim(0, 105)
    axis.legend(ncols=5, loc="upper center", bbox_to_anchor=(0.5, 1.16), fontsize=7.5)
    fig.savefig(CHARTS / "admission.png")


if __name__ == "__main__":
    main()
