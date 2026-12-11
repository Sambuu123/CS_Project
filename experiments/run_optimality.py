"""How far are the batching rules from the theoretical optimum?

Related work (Xu et al. 2023) casts batching with service time h + c*b as a
semi-Markov decision process (SMDP): serve now, or wait for the next arrival?
Part A solves that SMDP exactly for Poisson arrivals of known rate and compares
it with serving as soon as possible and with RA-K's closed form K*.
Part B runs the online rules, which must estimate the rate, h and c, on steady
Poisson load (against the SMDP optimum) and on held-out workloads.

Pre-registered criteria, fixed before the evaluation seeds 401-430 were run
(the rule and its 25 ms safety timer were chosen on DEV seeds and other shapes;
Part A had been tried for the base cost only):
  1. Part A: the closed form K* is within 1% of the SMDP optimum in every cell.
  2. Part B: for alpha = 20, 50 and 100, RA-K has a lower mean cost than RA-Opt
     over the 16 held-out cells, 95% CI excluding zero.
  3. No held-out cell where RA-K is more than 1% worse than RA-Opt.

Needs numpy. Writes results/optimality/ and tables; takes a few minutes.
"""

from __future__ import annotations

import math
import statistics

import numpy as np

from common import RESULTS, bootstrap_ci, group, job, run_jobs, write_csv, write_table
from run_generalization import COST_NAMES, COSTS
from streambatch import Workload, capacity_per_s, heldout_workloads, optimal_count
from streambatch.workloads import RateSegment

OUT = RESULTS / "optimality"
SEEDS = tuple(range(401, 431))
SHAPE_SEED = 5051
ALPHAS = (5.0, 20.0, 50.0, 100.0)
LOADS = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8)
STEADY_LOADS = (0.2, 0.4, 0.6, 0.8)
GRID = (2, 3, 4, 5, 7, 10, 14, 20, 30, 40)
MAX_BATCH = 128
STATES = 600  # queue lengths kept; longer queues are negligible below 80% load


class Smdp:
    """Average cost per event of threshold policies and of the optimal policy."""

    def __init__(self, rate: float, h: float, c: float) -> None:
        self.rate = rate
        n = np.arange(STATES + 1)
        taken = np.minimum(n, MAX_BATCH)
        self.n, self.service = n, h + c * taken
        self.after_service = np.zeros((STATES + 1, STATES + 1))
        log_factorial = np.array([math.lgamma(k + 1) for k in n])
        for i in range(1, STATES + 1):
            m = rate * self.service[i]
            p = np.exp(-m + n * math.log(m) - log_factorial)
            left = i - taken[i]
            self.after_service[i, left:] = p[: STATES + 1 - left]
            self.after_service[i, STATES] += max(0.0, 1 - self.after_service[i].sum())
        self.after_wait = np.zeros_like(self.after_service)
        self.after_wait[n[:-1], n[1:]] = 1

    def _evaluate(self, serve: np.ndarray, alpha: float):
        # cost = (events present) * time + alpha * busy time; by Little's law
        # its long-run rate divided by the arrival rate is mean latency + alpha * busy per event
        s, n, rate = self.service, self.n, self.rate
        serve_cost = n * s + rate * s * s / 2 + alpha * s
        wait_cost = n / rate
        a = np.eye(STATES + 1) - np.where(serve[:, None], self.after_service, self.after_wait)
        a[:, 0] = np.where(serve, s, 1 / rate)  # relative value of state 0 is 0; unknown 0 is the cost rate
        x = np.linalg.solve(a, np.where(serve, serve_cost, wait_cost))
        g, v = x[0], x.copy()
        v[0] = 0
        better_serve = (serve_cost - g * s + self.after_service @ v) < (wait_cost - g / rate + self.after_wait @ v) - 1e-9
        better_serve[0], better_serve[STATES] = False, True
        return g / rate, better_serve

    def threshold(self, k: int, alpha: float) -> float:
        serve = self.n >= k
        serve[STATES] = True
        return self._evaluate(serve, alpha)[0]

    def optimum(self, alpha: float) -> tuple[float, int, bool]:
        """Policy iteration; returns cost, smallest serving queue length, whether it is a threshold policy."""
        serve = self.n >= 1
        for _ in range(100):
            cost, improved = self._evaluate(serve, alpha)
            if (improved == serve).all():
                break
            serve = improved
        k = int(np.argmax(serve))
        return cost, k, bool(serve[k:].all())


def part_a() -> list[dict]:
    rows = []
    for cost_name, (h, c) in COSTS.items():
        for load in LOADS:
            rate = load * capacity_per_s(h, c) / 1000
            model = Smdp(rate, h, c)
            for alpha in ALPHAS:
                best, k_opt, is_threshold = model.optimum(alpha)
                k = optimal_count(rate, h, c, alpha)
                rows.append({"cost": cost_name, "load": load, "alpha": alpha, "optimum": best, "k_opt": k_opt,
                             "is_threshold": is_threshold, "k_formula": k,
                             "formula_gap": model.threshold(k, alpha) / best - 1,
                             "no_wait_gap": model.threshold(1, alpha) / best - 1})
    write_csv(OUT / "smdp.csv", rows)
    body = []
    for alpha in ALPHAS:
        mine = [r for r in rows if r["alpha"] == alpha]
        stat = lambda key: f'{100 * statistics.fmean(r[key] for r in mine):.2f} / {100 * max(r[key] for r in mine):.2f}'
        body.append([f"{alpha:g}", f'{min(r["k_opt"] for r in mine)}--{max(r["k_opt"] for r in mine)}', stat("formula_gap"), stat("no_wait_gap")])
        print(body[-1])
    print("all threshold policies:", all(r["is_threshold"] for r in rows))
    print("criterion 1:", max(r["formula_gap"] for r in rows) <= 0.01)
    write_table("optimality_smdp_table", "rrrr", [r"$\alpha$", "Оновчтой $K$", "$K^*$ томьёо", "Хүлээхгүй ($K=1$)"], body)
    return rows


def part_b(smdp_rows: list[dict]) -> None:
    specs: dict[str, dict] = {f"W{w}": {"kind": "fixed", "batch": MAX_BATCH, "wait": float(w)} for w in GRID}
    for a in ALPHAS:
        online = {"batch": MAX_BATCH, "cpu_weight": a, "prior_h_ms": 2.0, "prior_c_ms": 0.48}
        specs[f"ra_opt_a{a:g}"] = {"kind": "ra_opt", **online}
        specs[f"ra_k_a{a:g}"] = {"kind": "ra_k", "wait": 25.0, **online}
    jobs = []
    for cost_name, (h, c) in COSTS.items():
        costs, capacity = {"batch_overhead_ms": h, "per_event_service_ms": c}, capacity_per_s(h, c)
        for w in heldout_workloads(capacity, shape_seed=SHAPE_SEED):
            jobs += [job(w, s, name, spec, costs, cost=cost_name) for name, spec in specs.items() for s in SEEDS]
        for load in STEADY_LOADS:
            steady = Workload(f"load_{load:g}", 60.0, (RateSegment(0.0, 60.0, load * capacity),))
            jobs += [job(steady, s, name, spec, costs, cost=cost_name)
                     for name, spec in specs.items() if name.startswith("ra_") for s in SEEDS[:10]]
    cells = group(run_jobs(jobs), "cost", "workload", "policy")

    def j(row: dict, alpha: float) -> float:
        busy = float(row["modeled_cpu_utilization"]) * float(row["simulated_elapsed_ms"]) / int(row["completed_events"])
        return float(row["mean_latency_ms"]) + alpha * busy

    optimum = {(r["cost"], f'load_{r["load"]:g}', r["alpha"]): r["optimum"] for r in smdp_rows}
    keys = list(dict.fromkeys(k[:2] for k in cells))
    held = [k for k in keys if not k[1].startswith("load_")]
    steady_keys = [k for k in keys if k[1].startswith("load_")]
    summary, body, details, ok2, ok3 = [], [], [], True, True
    for a in ALPHAS:
        cost = {k: {p: {r["seed"]: j(r, a) for r in cells[(*k, p)]}
                    for p in specs if (*k, p) in cells} for k in keys}
        avg = {k: {p: statistics.fmean(v.values()) for p, v in cost[k].items()} for k in keys}
        oracle = {k: min(avg[k][f"W{w}"] for w in GRID) for k in held}
        ko, ro = f"ra_k_a{a:g}", f"ra_opt_a{a:g}"
        cell_diff = {k: avg[k][ko] / avg[k][ro] - 1 for k in held}
        seeds = [statistics.fmean(cost[k][ko][s] / cost[k][ro][s] - 1 for k in held) for s in SEEDS]
        low, high = bootstrap_ci(seeds)
        p95 = statistics.fmean(
            statistics.fmean(float(r["p95_latency_ms"]) for r in cells[(*k, ko)])
            / statistics.fmean(float(r["p95_latency_ms"]) for r in cells[(*k, ro)]) - 1 for k in held)
        gap = {p: [avg[k][p] / optimum[(*k, a)] - 1 for k in steady_keys] for p in (ko, ro)}
        regret = {p: statistics.fmean(avg[k][p] / oracle[k] - 1 for k in held) for p in (ko, ro)}
        record = {"alpha": a, "ra_k_steady_gap": statistics.fmean(gap[ko]), "ra_k_steady_gap_max": max(gap[ko]),
                  "ra_opt_steady_gap": statistics.fmean(gap[ro]), "ra_opt_steady_gap_max": max(gap[ro]),
                  "ra_k_vs_best_fixed": regret[ko], "ra_opt_vs_best_fixed": regret[ro],
                  "diff": statistics.fmean(seeds), "ci_low": low, "ci_high": high,
                  "worst_cell": max(cell_diff.values()), "cells_better": sum(d < 0 for d in cell_diff.values()), "p95_diff": p95}
        summary.append(record)
        print(record)
        details += [{"alpha": a, "cost": k[0], "workload": k[1], "ra_k": avg[k][ko], "ra_opt": avg[k][ro], "best_fixed": oracle[k],
                     "diff": cell_diff[k]} for k in held]
        ok2 &= a < 20 or high < 0
        ok3 &= max(cell_diff.values()) <= 0.01
        pc = lambda x: f"{100 * x:.1f}"
        body.append([f"{a:g}", f"{pc(statistics.fmean(gap[ro]))} / {pc(max(gap[ro]))}", f"{pc(statistics.fmean(gap[ko]))} / {pc(max(gap[ko]))}",
                     f"{100 * regret[ro]:+.1f}", f"{100 * regret[ko]:+.1f}",
                     f"{100 * record['diff']:+.2f} [{100 * low:+.2f}; {100 * high:+.2f}]", f'{record["cells_better"]}/{len(held)}'])
    print("criterion 2:", ok2, " criterion 3:", ok3)
    write_csv(OUT / "summary.csv", summary)
    write_csv(OUT / "cells.csv", details)
    write_table("optimality_online_table", "rrrrrrr",
                [r"$\alpha$", "RA-Opt", "RA-K", "RA-Opt", "RA-K", r"RA-K хасах RA-Opt, \% [95\% ИИ]", "Дээр"], body)


if __name__ == "__main__":
    part_b(part_a())
