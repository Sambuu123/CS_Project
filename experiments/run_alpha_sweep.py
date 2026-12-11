"""Is online adaptation worth it, or would ONE fixed wait do everywhere?

The generalization study compared RA-Opt with fixed settings that were chosen
elsewhere. The harder question is how RA-Opt compares with the single fixed W
that is best *in hindsight* over all 16 held-out cells. That W is found here on
the evaluation seeds themselves, which favours the fixed rule. The answer
depends on alpha, the price of CPU time, so it is swept.

New data: arrival seeds 301-330 and a new shape seed (4041). Regret is measured
against the best fixed W of each cell. Writes results/alpha_sweep/ and a table.
"""

from __future__ import annotations

import statistics

from common import RESULTS, bootstrap_ci, group, job, run_jobs, write_csv, write_table
from run_generalization import COSTS
from streambatch import capacity_per_s, heldout_workloads

OUT = RESULTS / "alpha_sweep"
SEEDS = tuple(range(301, 331))
SHAPE_SEED = 4041
ALPHAS = (5.0, 20.0, 50.0, 100.0, 200.0)
GRID = (2, 3, 4, 5, 7, 10, 14, 20, 30, 40)


def main() -> None:
    specs: dict[str, dict] = {f"W{w}": {"kind": "fixed", "batch": 128, "wait": float(w)} for w in GRID}
    for a in ALPHAS:
        for batch in (32, 128):
            specs[f"ra_opt_{batch}_a{a:g}"] = {"kind": "ra_opt", "batch": batch, "cpu_weight": a,
                                               "prior_h_ms": 2.0, "prior_c_ms": 0.48}
    jobs = []
    for cost_name, (h, c) in COSTS.items():
        costs = {"batch_overhead_ms": h, "per_event_service_ms": c}
        jobs += [job(w, s, name, spec, costs, cost=cost_name)
                 for w in heldout_workloads(capacity_per_s(h, c), shape_seed=SHAPE_SEED)
                 for name, spec in specs.items() for s in SEEDS]
    rows = run_jobs(jobs)
    cells = group(rows, "cost", "workload", "policy")
    keys = list(dict.fromkeys((k[0], k[1]) for k in cells))

    def j(row: dict, alpha: float) -> float:
        busy = float(row["modeled_cpu_utilization"]) * float(row["simulated_elapsed_ms"]) / int(row["completed_events"])
        return float(row["mean_latency_ms"]) + alpha * busy

    records, body = [], []
    for a in ALPHAS:
        cost = {k: {p: {r["seed"]: j(r, a) for r in cells[(*k, p)]} for p in specs} for k in keys}
        avg = {k: {p: statistics.fmean(v.values()) for p, v in cost[k].items()} for k in keys}
        oracle = {k: min((f"W{w}" for w in GRID), key=lambda p: avg[k][p]) for k in keys}

        def regret(policy: str) -> list[float]:
            return [avg[k][policy] / avg[k][oracle[k]] - 1 for k in keys]

        single = min((f"W{w}" for w in GRID), key=lambda p: statistics.fmean(regret(p)))
        ours = f"ra_opt_128_a{a:g}"
        diffs = [statistics.fmean((cost[k][ours][s] - cost[k][single][s]) / cost[k][oracle[k]][s] for k in keys) for s in SEEDS]
        low, high = bootstrap_ci(diffs)
        record = {"alpha": a, "single_best_w": single, "cell_best_w": " ".join(oracle[k][1:] for k in keys)}
        for label, policy in (("single", single), ("ra_opt_32", f"ra_opt_32_a{a:g}"), ("ra_opt_128", ours)):
            record |= {f"{label}_mean_regret": statistics.fmean(regret(policy)), f"{label}_max_regret": max(regret(policy))}
        record |= {"diff_mean": statistics.fmean(diffs), "diff_low": low, "diff_high": high}
        records.append(record)
        print(record)
        f = lambda label: f'{100 * record[f"{label}_mean_regret"]:.1f} / {100 * record[f"{label}_max_regret"]:.1f}'
        body.append([f"{a:g}", single[1:], f("single"), f("ra_opt_32"), f("ra_opt_128"),
                     f"{100 * record['diff_mean']:+.1f} [{100 * low:+.1f}; {100 * high:+.1f}]"])
    write_csv(OUT / "summary.csv", records)
    write_table("alpha_sweep_table", "rrrrrr",
                [r"$\alpha$", "Нэг $W$", r"Нэг тогтмол $W$", "RA-Opt (32)", "RA-Opt (128)", r"Ялгаа [95\% ИИ]"], body)


if __name__ == "__main__":
    main()
