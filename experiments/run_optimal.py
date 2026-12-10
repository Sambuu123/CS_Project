"""RA-Opt study: cost-optimal wait W* from an online model of lambda, h and c.

Cost per event: J = mean latency + alpha * CPU time per event (both in ms).
alpha says how many ms of latency one ms of CPU per event is worth.

Steps (results/optimal/, thesis/Chart/, thesis/results/):
1. latency model:   closed-form mean latency vs simulation (fixed B=128).
2. W* check:        regret of the closed-form W* against a simulated W grid.
3. comparison:      RA-Opt vs RA-CPU vs the best fixed W per workload. The fixed
                    W is chosen on DEV_SEEDS with knowledge of the workload (an
                    oracle advantage); everything is reported on EVAL_SEEDS.
4. estimator:       how the online estimates of lambda, h, c follow the truth.
"""

from __future__ import annotations

import math
import statistics

from common import (
    CHARTS, DEV_SEEDS, EVAL_SEEDS, POLICIES, RESULTS, SHORT_SEEDS, WORKLOAD_NAMES,
    bootstrap_ci, group, job, plot_style, run_jobs, write_csv, write_table,
)
from streambatch import (
    AdaptiveConfig, OptimalWaitController, SimulationConfig, Workload, optimal_wait_ms,
    run_simulation, standard_workloads,
)
from streambatch.workloads import RateSegment

OUT = RESULTS / "optimal"
CFG = SimulationConfig()
H, C = CFG.batch_overhead_ms, CFG.per_event_service_ms
ALPHAS = (5.0, 20.0, 50.0)
RATES = (200, 500, 900, 1200)
WAIT_GRID = (2, 3, 4, 5, 7, 10, 14, 20, 30)


def constant(rate: float, duration_s: float = 15.0) -> Workload:
    return Workload(f"rate_{rate:g}", duration_s, (RateSegment(0.0, duration_s, float(rate)),))


def fixed_wait(wait: float) -> dict[str, object]:
    return {"kind": "fixed", "batch": 128, "wait": float(wait)}


def predicted_latency(rate_per_s: float, wait_ms: float) -> float:
    """Light-load mean latency; x = 1 + lambda*W is the mean batch size."""
    lam = rate_per_s / 1000.0
    x = 1 + lam * wait_ms
    return (wait_ms + lam * wait_ms**2 / 2) / x + H + C * (x + (x - 1) / x)


def predicted_cpu_per_event(rate_per_s: float, wait_ms: float) -> float:
    return C + H / (1 + rate_per_s / 1000.0 * wait_ms)


def cpu_per_event(row: dict[str, object]) -> float:
    return float(row["modeled_cpu_utilization"]) * float(row["simulated_elapsed_ms"]) / max(
        1, int(row["completed_events"])
    )


def cost(row: dict[str, object], alpha: float) -> float:
    return float(row["mean_latency_ms"]) + alpha * cpu_per_event(row)


def avg(values) -> float:
    return statistics.fmean(values)


def latency_model() -> None:
    waits = (2, 3, 5, 7, 10, 14, 20, 30, 40)
    rows = run_jobs([
        job(constant(rate), seed, f"W{wait}", fixed_wait(wait), rate=rate, wait=wait)
        for rate in RATES for wait in waits for seed in SHORT_SEEDS
    ])
    records = []
    for (rate, wait), runs in group(rows, "rate", "wait").items():
        simulated = avg(float(r["mean_latency_ms"]) for r in runs)
        predicted = predicted_latency(rate, wait)
        records.append({
            "rate": rate, "wait_ms": wait, "predicted_latency": predicted,
            "simulated_latency": simulated, "relative_error": (simulated - predicted) / predicted,
            "predicted_cpu_per_event": predicted_cpu_per_event(rate, wait),
            "simulated_cpu_per_event": avg(cpu_per_event(r) for r in runs),
            # the model assumes the previous batch ends before the next timeout
            "service_fits": H + C * (1 + rate / 1000 * wait) <= wait + 1000 / rate,
        })
    write_csv(OUT / "latency_model.csv", records)
    fitting = [r for r in records if r["service_fits"]]
    print("latency model: max |rel error| where the model applies:",
          f'{max(abs(r["relative_error"]) for r in fitting):.3%}',
          "| all W:", f'{max(abs(r["relative_error"]) for r in records):.3%}')

    plt = plot_style()
    fig, axis = plt.subplots(figsize=(6.2, 3.4))
    xs = [w / 4 for w in range(4, 161)]
    for rate, color in zip(RATES, ("#c3c2b7", "#1baf7a", "#2a78d6", "#4a3aa7")):
        axis.plot(xs, [predicted_latency(rate, x) for x in xs], color=color, label=f"{rate} бичлэг/с")
        points = sorted((r["wait_ms"], r["simulated_latency"]) for r in records if r["rate"] == rate)
        axis.scatter(*zip(*points), color=color, s=14, zorder=3)
    axis.set_xlabel("Хүлээлгийн босго W (мс)")
    axis.set_ylabel("Дундаж саатал (мс)")
    axis.legend(title="шугам: томьёо, цэг: симуляц", fontsize=8, title_fontsize=8)
    fig.savefig(CHARTS / "optimal_latency_model.png")
    plt.close(fig)


def wstar_check() -> None:
    grid = tuple(range(1, 41))
    jobs = [
        job(constant(rate), seed, f"W{w}", fixed_wait(w), rate=rate, wait=float(w), alpha=None)
        for rate in RATES for w in grid for seed in SHORT_SEEDS
    ]
    targets = {(rate, alpha): optimal_wait_ms(rate / 1000, H, C, alpha) for rate in RATES for alpha in ALPHAS}
    jobs += [
        job(constant(rate), seed, "W*", fixed_wait(max(1e-3, w)), rate=rate, wait=w, alpha=alpha)
        for (rate, alpha), w in targets.items() for seed in SHORT_SEEDS
    ]
    rows = run_jobs(jobs)
    grid_rows = group([r for r in rows if r["alpha"] is None], "rate", "wait")
    star_rows = group([r for r in rows if r["alpha"] is not None], "rate", "alpha")
    records = []
    for (rate, alpha), w_star in targets.items():
        costs = {w: avg(cost(r, alpha) for r in grid_rows[(rate, float(w))]) for w in grid}
        best_w = min(costs, key=costs.get)
        at_star = avg(cost(r, alpha) for r in star_rows[(rate, alpha)])
        records.append({
            "rate": rate, "alpha": alpha, "w_star": w_star, "grid_best_w": best_w,
            "cost_at_w_star": at_star, "grid_best_cost": costs[best_w],
            "regret": at_star / costs[best_w] - 1,
        })
    write_csv(OUT / "wstar.csv", records)
    print("W* regret: max", f'{max(r["regret"] for r in records):.3%}')
    write_table(
        "optimal_wstar_table", "rrrrr",
        [r"$\lambda$ (бичлэг/с)", r"$\alpha$", r"$W^*$ (мс)", r"Шилдэг $W$ (мс)", r"Алдагдал (\%)"],
        [[f'{r["rate"]}', f'{r["alpha"]:g}', f'{r["w_star"]:.2f}', f'{r["grid_best_w"]}',
          f'{100 * r["regret"]:.2f}'] for r in records],
        groups=len(ALPHAS),
    )


def comparison() -> None:
    workloads = standard_workloads()
    fixed = {f"fixed_W{w}": fixed_wait(w) for w in WAIT_GRID}
    adaptive = {f"ra_opt_a{a:g}": {"kind": "ra_opt", "cpu_weight": a} for a in ALPHAS}
    adaptive["cpu_budget"] = POLICIES["cpu_budget"]
    rows = run_jobs(
        [job(w, s, name, spec) for w in workloads for name, spec in fixed.items()
         for s in DEV_SEEDS + EVAL_SEEDS]
        + [job(w, s, name, spec) for w in workloads for name, spec in adaptive.items()
           for s in EVAL_SEEDS]
    )
    for row in rows:
        row["cpu_ms_per_event"] = cpu_per_event(row)
    write_csv(OUT / "comparison_runs.csv", rows)
    cells = group(rows, "workload", "policy")
    eval_set = set(EVAL_SEEDS)

    records = []
    for workload in workloads:
        name = workload.name
        for alpha in ALPHAS:
            # oracle: best fixed W for this workload, chosen on development seeds
            best = min(fixed, key=lambda p: avg(cost(r, alpha) for r in cells[(name, p)] if r["seed"] in DEV_SEEDS))
            fixed_eval = {r["seed"]: r for r in cells[(name, best)] if r["seed"] in eval_set}
            opt_eval = {r["seed"]: r for r in cells[(name, f"ra_opt_a{alpha:g}")]}
            cpu_eval = {r["seed"]: r for r in cells[(name, "cpu_budget")]}
            diffs = [cost(opt_eval[s], alpha) - cost(fixed_eval[s], alpha) for s in EVAL_SEEDS]
            low, high = bootstrap_ci(diffs)
            records.append({
                "workload": name, "alpha": alpha, "best_fixed": best,
                "j_ra_opt": avg(cost(r, alpha) for r in opt_eval.values()),
                "j_best_fixed": avg(cost(r, alpha) for r in fixed_eval.values()),
                "j_cpu_budget": avg(cost(r, alpha) for r in cpu_eval.values()),
                "diff_vs_fixed": avg(diffs), "ci_low": low, "ci_high": high,
                "p95_ra_opt": avg(float(r["p95_latency_ms"]) for r in opt_eval.values()),
                "p95_best_fixed": avg(float(r["p95_latency_ms"]) for r in fixed_eval.values()),
                "p95_cpu_budget": avg(float(r["p95_latency_ms"]) for r in cpu_eval.values()),
            })
    write_csv(OUT / "comparison.csv", records)
    for r in records:
        print(f'{r["workload"]:11} a={r["alpha"]:<4g} RA-Opt {r["j_ra_opt"]:9.2f} '
              f'fixed({r["best_fixed"]}) {r["j_best_fixed"]:9.2f} RA-CPU {r["j_cpu_budget"]:9.2f} '
              f'diff {r["diff_vs_fixed"]:+.2f} [{r["ci_low"]:+.2f}, {r["ci_high"]:+.2f}]')
    write_table(
        "optimal_comparison_table", "llrrrrr",
        ["Ачаалал", r"$\alpha$", "RA-Opt", r"Шилдэг тогтмол", "RA-CPU", r"Ялгаа (95\% CI)", r"Тогтмол $W$"],
        [[WORKLOAD_NAMES[r["workload"]], f'{r["alpha"]:g}', f'{r["j_ra_opt"]:.2f}',
          f'{r["j_best_fixed"]:.2f}', f'{r["j_cpu_budget"]:.2f}',
          f'{r["diff_vs_fixed"]:+.2f} [{r["ci_low"]:+.2f}, {r["ci_high"]:+.2f}]',
          r["best_fixed"].removeprefix("fixed_W")] for r in records],
        groups=len(ALPHAS),
    )


class _Recording(OptimalWaitController):
    """RA-Opt that keeps its estimates after every update."""

    def update(self, snapshot):  # type: ignore[override]
        config = super().update(snapshot)
        self.history.append({
            "time_ms": snapshot.now_ms, "rate_hat": self.model.rate_per_ms or 0.0,
            "h_hat": self.model.h_ms, "c_hat": self.model.c_ms, "wait_ms": config.max_wait_ms,
        })
        return config


def estimator() -> None:
    contention = ((5000.0, 10000.0, 1.6),)
    cases = {
        "step": (standard_workloads()[1], CFG),
        "contention": (constant(900), SimulationConfig(slowdowns=contention)),
    }
    records = []
    for case, (workload, cfg) in cases.items():
        controller = _Recording(AdaptiveConfig(32, 20.0), cfg.memory_budget_bytes, cpu_weight=20.0)
        controller.history = []
        run_simulation(workload, EVAL_SEEDS[0], lambda c, k=controller: k, cfg)
        for entry in controller.history:
            t = entry["time_ms"]
            true_rate = next(s.rate_per_s for s in workload.segments if s.start_s * 1000 <= t < s.end_s * 1000) \
                if t < workload.duration_s * 1000 else 0.0
            factor = next((f for a, b, f in cfg.slowdowns if a <= t < b), 1.0)
            records.append({"case": case, **entry, "true_rate": true_rate / 1000,
                            "true_h": H * factor, "true_c": C * factor})
    write_csv(OUT / "estimator.csv", records)

    plt = plot_style()
    fig, axes = plt.subplots(1, 2, figsize=(7.4, 3.0))
    step = [r for r in records if r["case"] == "step" and r["time_ms"] <= 15000]
    axes[0].plot([r["time_ms"] / 1000 for r in step], [1000 * r["rate_hat"] for r in step],
                 color="#4a3aa7", label="үнэлгээ")
    axes[0].plot([r["time_ms"] / 1000 for r in step], [1000 * r["true_rate"] for r in step],
                 color="#898781", linestyle="--", label="бодит")
    axes[0].set_title(r"Шаталсан ачаалал: $\hat\lambda$ (бичлэг/с)", fontsize=10)
    axes[0].set_xlabel("Хугацаа (с)")
    axes[0].legend(fontsize=8)
    cont = [r for r in records if r["case"] == "contention" and r["time_ms"] <= 15000]
    times = [r["time_ms"] / 1000 for r in cont]
    axes[1].plot(times, [r["h_hat"] for r in cont], color="#1baf7a", label=r"$\hat h$")
    axes[1].plot(times, [r["true_h"] for r in cont], color="#1baf7a", linestyle="--", linewidth=1)
    axes[1].plot(times, [10 * r["c_hat"] for r in cont], color="#eb6834", label=r"$10\hat c$")
    axes[1].plot(times, [10 * r["true_c"] for r in cont], color="#eb6834", linestyle="--", linewidth=1)
    axes[1].set_title("CPU өрсөлдөөн 5–10 с: зардлын үнэлгээ (мс)", fontsize=10)
    axes[1].set_xlabel("Хугацаа (с)")
    axes[1].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(CHARTS / "optimal_estimator.png")
    plt.close(fig)
    for case in cases:
        part = [r for r in records if r["case"] == case and r["true_rate"] > 0]
        rate_err = statistics.median(abs(r["rate_hat"] - r["true_rate"]) / r["true_rate"] for r in part)
        h_err = statistics.median(abs(r["h_hat"] - r["true_h"]) / r["true_h"] for r in part)
        print(f"estimator {case}: median |rate err| {rate_err:.1%}, median |h err| {h_err:.1%}")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for step in (latency_model, wstar_check, comparison, estimator):
        print(f"== {step.__name__}")
        step()


if __name__ == "__main__":
    main()
