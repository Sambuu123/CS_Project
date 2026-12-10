"""Extended study: theory check, load sweep, fixed grid, ablation, sensitivity,
CPU contention and robustness across scenarios. Writes results/extended/."""

from __future__ import annotations

from common import (
    CHARTS, COLORS, EVAL_SEEDS, MARKERS, POLICIES, POLICY_NAMES, RESULTS, SHORT_SEEDS,
    WORKLOAD_NAMES, group, job, mean, plain_log, plot_style, run_jobs, write_csv, write_table,
)
from streambatch import SimulationConfig, Workload, standard_workloads
from streambatch.workloads import RateSegment

OUT = RESULTS / "extended"
CFG = SimulationConfig()
GRID = {
    f"B{b}/W{w}": {"kind": "fixed", "batch": b, "wait": float(w)}
    for b in (16, 32, 64, 128)
    for w in (2, 5, 10, 20, 50)
}
ADAPTIVE = {name: POLICIES[name] for name in ("latency_only", "resource_aware", "cpu_budget")}
SWEEP = ("latency_only", "resource_aware", "fixed_128", "fixed_128_w10", "cpu_budget")
CONTENTION = {"slowdowns": ((5000.0, 10000.0, 1.6),)}


def constant(rate: float, duration_s: float = 15.0) -> Workload:
    return Workload(f"rate_{rate:g}", duration_s, (RateSegment(0.0, duration_s, float(rate)),))


def predicted_utilization(rate_per_s: float, wait_ms: float) -> float:
    """u(W) = lambda*c + lambda*h / (1 + lambda*W), lambda in events/ms."""
    lam = rate_per_s / 1000.0
    return lam * CFG.per_event_service_ms + lam * CFG.batch_overhead_ms / (1 + lam * wait_ms)


def theory() -> None:
    rates, waits = (200, 400, 600, 800, 1000, 1200, 1400), (5, 10, 20)
    rows = run_jobs(
        [
            job(constant(rate), seed, f"W{wait}", {"kind": "fixed", "batch": 128, "wait": float(wait)},
                rate=rate, wait=wait)
            for rate in rates for wait in waits for seed in SHORT_SEEDS
        ]
    )
    records = []
    for (rate, wait), runs in group(rows, "rate", "wait").items():
        measured = mean(runs, "modeled_cpu_utilization")
        predicted = predicted_utilization(rate, wait)
        records.append({"rate": rate, "wait_ms": wait, "predicted": predicted,
                        "simulated": measured, "error": measured - predicted})
    write_csv(OUT / "theory.csv", records)
    print("theory max |error| =", max(abs(r["error"]) for r in records))
    plt = plot_style()
    fig, axis = plt.subplots(figsize=(6, 3.4))
    for wait, color, marker in zip(waits, ("#eb6834", "#2a78d6", "#4a3aa7"), "D^o"):
        xs = list(range(200, 1401, 20))
        axis.plot(xs, [100 * predicted_utilization(x, wait) for x in xs], color=color)
        points = [r for r in records if r["wait_ms"] == wait]
        axis.plot([r["rate"] for r in points], [100 * r["simulated"] for r in points], marker,
                  color=color, markersize=6, markeredgecolor="white", label=f"W = {wait} мс")
    axis.set_xlabel("Оролтын хурд (бичлэг/с)")
    axis.set_ylabel("Завгүй хувь (%)")
    axis.legend(title="шугам: томьёо, цэг: симуляц")
    fig.savefig(CHARTS / "theory.png")
    plt.close(fig)


def load_sweep() -> None:
    rates = tuple(range(200, 2201, 200))
    rows = run_jobs(
        [
            job(constant(rate), seed, name, POLICIES[name], rate=rate)
            for rate in rates for name in SWEEP for seed in SHORT_SEEDS
        ]
    )
    records = [
        {"rate": rate, "policy": policy, "p95_ms": mean(runs, "p95_latency_ms"),
         "mean_ms": mean(runs, "mean_latency_ms"), "cpu": mean(runs, "modeled_cpu_utilization")}
        for (rate, policy), runs in group(rows, "rate", "policy").items()
    ]
    write_csv(OUT / "load_sweep.csv", records)
    plt = plot_style()
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8))
    for name in SWEEP:
        points = [r for r in records if r["policy"] == name]
        style = dict(color=COLORS[name], marker=MARKERS[name], markersize=5.5,
                     markeredgecolor="white", label=POLICY_NAMES[name])
        axes[0].plot([r["rate"] for r in points], [r["p95_ms"] for r in points], **style)
        axes[1].plot([r["rate"] for r in points], [100 * r["cpu"] for r in points], **style)
    plain_log(axes[0], (5, 10, 20, 50, 100, 500, 1000, 5000))
    axes[0].set_title("P95 саатал (мс, логарифм хуваарь)", fontsize=10)
    axes[1].axhspan(65, 75, color="#e1e0d9", alpha=0.6, linewidth=0)
    axes[1].set_title("Боловсруулагчийн завгүй хувь (%), саарал: RA-CPU зорилт", fontsize=10)
    for axis in axes:
        axis.set_xlabel("Оролтын хурд (бичлэг/с)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncols=5, bbox_to_anchor=(0.5, -0.07))
    fig.tight_layout()
    fig.savefig(CHARTS / "load_sweep.png")
    plt.close(fig)


def fixed_grid() -> None:
    specs = {**GRID, **ADAPTIVE}
    rows = run_jobs(
        [
            job(workload, seed, name, spec)
            for workload in standard_workloads() for name, spec in specs.items() for seed in SHORT_SEEDS
        ]
    )
    records = [
        {"workload": workload, "policy": policy, "p95_ms": mean(runs, "p95_latency_ms"),
         "mean_ms": mean(runs, "mean_latency_ms"), "cpu": mean(runs, "modeled_cpu_utilization")}
        for (workload, policy), runs in group(rows, "workload", "policy").items()
    ]
    write_csv(OUT / "fixed_grid.csv", records)
    plt = plot_style()
    fig, axes = plt.subplots(2, 2, figsize=(9, 6.4))
    for axis, (workload, title) in zip(axes.flat, WORKLOAD_NAMES.items()):
        points = {r["policy"]: r for r in records if r["workload"] == workload}
        fixed = [points[name] for name in GRID]
        axis.plot([100 * p["cpu"] for p in fixed], [p["mean_ms"] for p in fixed], "s",
                  color="#a3a299", markersize=5, markeredgecolor="white", label="Тогтмол (20 тохиргоо)")
        for name in ADAPTIVE:
            axis.plot(100 * points[name]["cpu"], points[name]["mean_ms"], MARKERS[name],
                      color=COLORS[name], markersize=9, markeredgecolor="white", label=POLICY_NAMES[name])
        plain_log(axis, (5, 10, 20, 30, 50, 100, 200, 300, 400, 600, 900))
        axis.set_title(title, fontsize=10)
        axis.set_xlabel("Боловсруулагчийн завгүй хувь (%)")
        axis.set_ylabel("Дундаж саатал (мс)")
    handles, labels = axes.flat[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncols=4, bbox_to_anchor=(0.5, -0.04))
    fig.tight_layout()
    fig.savefig(CHARTS / "pareto.png")
    plt.close(fig)


def ablation() -> None:
    never = 1e9
    variants = {
        "RA": POLICIES["resource_aware"],
        "RA, санах ойн дүрэмгүй": {"kind": "resource_aware", "memory_pressure_ratio": never},
        "RA-CPU": POLICIES["cpu_budget"],
        "RA-CPU, $W=20$ мс тогтмол": {"kind": "cpu_budget", "wait_factor": 1.0},
        "RA-CPU, $B=32$ тогтмол": {"kind": "cpu_budget", "batch_growth": 1.0},
        "RA-CPU, $W$ дээд хязгаар 100 мс": {"kind": "cpu_budget", "wait_ceiling_ms": 100.0},
    }
    rows = run_jobs(
        [
            job(workload, seed, name, spec)
            for workload in standard_workloads() for name, spec in variants.items() for seed in EVAL_SEEDS
        ]
    )
    cells = group(rows, "policy", "workload")
    write_csv(OUT / "ablation.csv", [
        {"variant": variant, "workload": workload, "p95_ms": mean(runs, "p95_latency_ms"),
         "mean_ms": mean(runs, "mean_latency_ms"), "cpu": mean(runs, "modeled_cpu_utilization"),
         "peak_memory_mb": mean(runs, "peak_modeled_memory_bytes") / 1e6}
        for (variant, workload), runs in cells.items()
    ])
    write_table(
        "ablation_table", "lrrrr", ["Хувилбар", *WORKLOAD_NAMES.values()],
        [
            [variant] + [
                f'{mean(cells[(variant, w)], "p95_latency_ms"):.1f} / '
                f'{100 * mean(cells[(variant, w)], "modeled_cpu_utilization"):.1f}'
                for w in WORKLOAD_NAMES
            ]
            for variant in variants
        ],
    )


def sensitivity() -> None:
    settings = (
        [("monitor", f"$T_{{monitor}}={v}$ мс", {"monitor_interval_ms": float(v)}, {}) for v in (50, 100, 200, 500)]
        + [("target", f"$U^*={round(100 * v)}\\%$", {}, {"cpu_target": v}) for v in (0.6, 0.7, 0.8, 0.9)]
        + [("factor", f"$\\kappa={v}$", {}, {"wait_factor": v}) for v in (1.1, 1.25, 1.5)]
    )
    rows = run_jobs(
        [
            job(workload, seed, "cpu_budget", {"kind": "cpu_budget", **options}, overrides, setting=label)
            for _, label, overrides, options in settings
            for workload in standard_workloads() for seed in SHORT_SEEDS
        ]
    )
    cells = group(rows, "setting", "workload")
    write_csv(OUT / "sensitivity.csv", [
        {"setting": s, "workload": w, "p95_ms": mean(r, "p95_latency_ms"),
         "mean_ms": mean(r, "mean_latency_ms"), "cpu": mean(r, "modeled_cpu_utilization")}
        for (s, w), r in cells.items()
    ])
    write_table(
        "sensitivity_table", "lrrrr", ["Тохиргоо", *WORKLOAD_NAMES.values()],
        [
            [label] + [
                f'{mean(cells[(label, w)], "p95_latency_ms"):.1f} / '
                f'{100 * mean(cells[(label, w)], "modeled_cpu_utilization"):.1f}'
                for w in WORKLOAD_NAMES
            ]
            for _, label, _, _ in settings
        ],
        groups=4,
    )


def contention() -> None:
    rates = (900, 1200)
    rows = run_jobs(
        [
            job(constant(rate), seed, name, POLICIES[name], CONTENTION, rate=rate)
            for rate in rates for name in SWEEP for seed in EVAL_SEEDS
        ]
    )
    cells = group(rows, "rate", "policy")
    write_csv(OUT / "contention.csv", [
        {"rate": rate, "policy": policy, "p95_ms": mean(runs, "p95_latency_ms"),
         "mean_ms": mean(runs, "mean_latency_ms"), "cpu": mean(runs, "modeled_cpu_utilization"),
         "miss": mean(runs, "deadline_violation_rate")}
        for (rate, policy), runs in cells.items()
    ])
    write_table(
        "contention_table", "lrrrrrr",
        ["Арга"] + [f"{m} ({r}/с)" for r in rates for m in ("P95", "Дундаж", r"Завгүй \%")],
        [
            [POLICY_NAMES[name]] + [
                value
                for rate in rates
                for value in (
                    f'{mean(cells[(rate, name)], "p95_latency_ms"):.1f}',
                    f'{mean(cells[(rate, name)], "mean_latency_ms"):.1f}',
                    f'{100 * mean(cells[(rate, name)], "modeled_cpu_utilization"):.1f}',
                )
            ]
            for name in SWEEP
        ],
    )


def robustness() -> None:
    """Regret of J = (P95/target + CPU + memory/budget) / 3 over 24 scenarios."""
    specs = {**GRID, **ADAPTIVE}
    rows = run_jobs(
        [
            job(workload, seed, name, spec,
                {"batch_overhead_ms": h, **(CONTENTION if slow else {})}, h=h, slow=slow)
            for workload in standard_workloads() for h in (0.5, 2.0, 8.0) for slow in (False, True)
            for name, spec in specs.items() for seed in SHORT_SEEDS
        ]
    )
    cost = {
        key: (
            mean(runs, "p95_latency_ms") / CFG.latency_target_ms
            + mean(runs, "modeled_cpu_utilization")
            + mean(runs, "peak_modeled_memory_bytes") / CFG.memory_budget_bytes
        ) / 3
        for key, runs in group(rows, "workload", "h", "slow", "policy").items()
    }
    best: dict[tuple, float] = {}
    for (*scenario, policy), value in cost.items():
        if policy in GRID:
            best[tuple(scenario)] = min(value, best.get(tuple(scenario), float("inf")))
    records = []
    for policy in specs:
        regrets = [cost[(*scenario, policy)] / value - 1 for scenario, value in best.items()]
        records.append({"policy": policy, "mean_regret": sum(regrets) / len(regrets),
                        "max_regret": max(regrets)})
    records.sort(key=lambda r: r["mean_regret"])
    write_csv(OUT / "robustness.csv", records)
    write_csv(OUT / "robustness_costs.csv", [
        {"workload": w, "h_ms": h, "contention": s, "policy": p, "J": v}
        for (w, h, s, p), v in cost.items()
    ])
    shown = [r for i, r in enumerate(records)
             if i < 3 or r["policy"] in ADAPTIVE or r["policy"] in ("B128/W20", "B32/W20", "B128/W10")]
    write_table(
        "robustness_table", "rlrr",
        ["Байр", "Арга", r"Дундаж алдагдал (\%)", r"Хамгийн их алдагдал (\%)"],
        [
            [str(records.index(r) + 1), POLICY_NAMES.get(r["policy"], "Тогтмол " + r["policy"]),
             f'{100 * r["mean_regret"]:.1f}', f'{100 * r["max_regret"]:.1f}']
            for r in shown
        ],
    )


def overload() -> None:
    """2200 events/s is above capacity: test the RA memory rule and the run length."""
    variants = {
        "Сааталд суурилсан": POLICIES["latency_only"],
        "RA": POLICIES["resource_aware"],
        "RA, санах ойн дүрэмгүй": {"kind": "resource_aware", "memory_pressure_ratio": 1e9},
        "Тогтмол 128/20": POLICIES["fixed_128"],
        "RA-CPU": POLICIES["cpu_budget"],
    }
    durations = (15, 30, 60)
    rows = run_jobs(
        [
            job(constant(2200, duration), seed, name, spec, duration=duration)
            for duration in durations for name, spec in variants.items() for seed in SHORT_SEEDS
        ]
    )
    cells = group(rows, "policy", "duration")
    write_csv(OUT / "overload.csv", [
        {"variant": variant, "duration_s": duration, "p95_ms": mean(runs, "p95_latency_ms"),
         "mean_ms": mean(runs, "mean_latency_ms"), "peak_queue": mean(runs, "peak_queue_length"),
         "final_batch": mean(runs, "final_batch_size")}
        for (variant, duration), runs in cells.items()
    ])
    write_table(
        "overload_table", "lrrrr",
        ["Хувилбар", *(f"{d} с" for d in durations), "Эцсийн $B$ (15 с)"],
        [
            [variant, *(f'{mean(cells[(variant, d)], "p95_latency_ms"):.1f}' for d in durations),
             f'{mean(cells[(variant, 15)], "final_batch_size"):.0f}']
            for variant in variants
        ],
    )


def main() -> None:
    for step in (theory, load_sweep, fixed_grid, ablation, overload, sensitivity, contention, robustness):
        step()
        print("done:", step.__name__, flush=True)


if __name__ == "__main__":
    main()
