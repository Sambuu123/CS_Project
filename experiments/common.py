"""Policies, seeds, statistics and chart style shared by every experiment."""

from __future__ import annotations

import csv
import os
import random
import statistics
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path
from typing import Callable

from streambatch import (
    AdaptiveConfig,
    AdmitAll,
    ClipperAimdController,
    CountThresholdController,
    CpuBudgetController,
    DropExpired,
    EarlyDrop,
    FixedController,
    FixedPointIntervalController,
    GuardedAdmission,
    LatencyOnlyController,
    OptimalWaitController,
    PredictiveAdmission,
    QueueCap,
    ResourceAwareController,
    SimulationConfig,
    Workload,
    run_simulation,
)
from streambatch.controllers import Controller

# Controllers were designed on DEV_SEEDS; every reported result uses EVAL_SEEDS.
DEV_SEEDS = (7, 19, 31)
EVAL_SEEDS = tuple(range(101, 131))
SHORT_SEEDS = EVAL_SEEDS[:10]

RESULTS = Path("results")
THESIS_RESULTS = Path("thesis/results")
CHARTS = Path("thesis/Chart")

WORKLOAD_NAMES = {
    "steady": "Тогтвортой",
    "step": "Шаталсан",
    "bursty": "Огцом",
    "sinusoidal": "Синусоид",
}
POLICY_NAMES = {
    "fixed": "Тогтмол 32/20",
    "fixed_64": "Тогтмол 64/20",
    "fixed_128": "Тогтмол 128/20",
    "fixed_128_w10": "Тогтмол 128/10",
    "latency_only": "Сааталд суурилсан",
    "resource_aware": "RA",
    "cpu_budget": "RA-CPU",
}
COLORS = {
    "fixed": "#c3c2b7",
    "fixed_64": "#a3a299",
    "fixed_128": "#52514e",
    "fixed_128_w10": "#eb6834",
    "latency_only": "#2a78d6",
    "resource_aware": "#1baf7a",
    "cpu_budget": "#4a3aa7",
}
MARKERS = {
    "fixed": "v",
    "fixed_64": "<",
    "fixed_128": "s",
    "fixed_128_w10": "D",
    "latency_only": "^",
    "resource_aware": "P",
    "cpu_budget": "o",
}


def make_controller(spec: dict[str, object], cfg: SimulationConfig) -> Controller:
    """Build a controller from a picklable description."""
    options = dict(spec)
    kind = options.pop("kind")
    options.pop("admission", None)
    initial = AdaptiveConfig(
        int(options.pop("batch", cfg.initial_batch_size)),
        float(options.pop("wait", cfg.initial_max_wait_ms)),
    )
    if kind == "fixed":
        return FixedController(initial)
    if kind == "clipper_aimd":
        return ClipperAimdController(initial, min_batch_size=cfg.min_batch_size,
                                     max_batch_size=cfg.max_batch_size, **options)
    if kind == "das_fixed_point":
        return FixedPointIntervalController(initial, min_wait_ms=cfg.min_wait_ms,
                                            max_wait_ms=cfg.max_wait_ms, **options)
    limits = {
        "min_batch_size": cfg.min_batch_size,
        "max_batch_size": cfg.max_batch_size,
        "min_wait_ms": cfg.min_wait_ms,
    }
    if kind == "cpu_budget":
        return CpuBudgetController(
            initial, memory_budget_bytes=cfg.memory_budget_bytes, **{**limits, **options}
        )
    limits["max_wait_ms"] = cfg.max_wait_ms
    if kind in ("ra_opt", "ra_k"):
        return (OptimalWaitController if kind == "ra_opt" else CountThresholdController)(
            initial,
            memory_budget_bytes=cfg.memory_budget_bytes,
            prior_h_ms=float(options.pop("prior_h_ms", cfg.batch_overhead_ms)),
            prior_c_ms=float(options.pop("prior_c_ms", cfg.per_event_service_ms)),
            charge=str(options.pop("charge", "service")),
            **{**limits, **options},
        )
    if kind == "latency_only":
        return LatencyOnlyController(
            initial, latency_target_ms=cfg.latency_target_ms, **{**limits, **options}
        )
    if kind == "resource_aware":
        return ResourceAwareController(
            initial,
            latency_target_ms=cfg.latency_target_ms,
            memory_budget_bytes=cfg.memory_budget_bytes,
            **{**limits, **options},
        )
    raise ValueError(f"unknown controller kind: {kind}")


POLICIES: dict[str, dict[str, object]] = {
    "fixed": {"kind": "fixed"},
    "fixed_64": {"kind": "fixed", "batch": 64},
    "fixed_128": {"kind": "fixed", "batch": 128},
    "fixed_128_w10": {"kind": "fixed", "batch": 128, "wait": 10.0},
    "latency_only": {"kind": "latency_only"},
    "resource_aware": {"kind": "resource_aware"},
    "cpu_budget": {"kind": "cpu_budget"},
}


def make_admission(spec: dict[str, object], target_ms: float):
    """Build the admission policy named by ``spec["admission"]``, e.g. ``("cap", 100)``."""
    name, *args = spec.get("admission", ("none",))
    return {"none": AdmitAll, "cap": QueueCap, "expired": DropExpired,
            "early": EarlyDrop, "ra_adm": GuardedAdmission, "ra_adm_noguard": PredictiveAdmission}[name](
        *(() if name == "none" else args if name == "cap" else (target_ms, *args)))


def factory(spec: dict[str, object]) -> Callable[[SimulationConfig], Controller]:
    return lambda cfg: make_controller(spec, cfg)


def controller_factories() -> dict[str, Callable[[SimulationConfig], Controller]]:
    return {name: factory(spec) for name, spec in POLICIES.items()}


def _run(job: tuple) -> dict[str, object]:
    labels, workload, seed, policy, spec, overrides = job
    config = replace(SimulationConfig(), **overrides)
    result = run_simulation(workload, seed, factory(spec), config=config, policy_name=policy,
                            admission=make_admission(spec, config.latency_target_ms))
    return {**labels, **asdict(result)}


def job(
    workload: Workload,
    seed: int,
    policy: str,
    spec: dict[str, object],
    overrides: dict[str, object] | None = None,
    **labels: object,
) -> tuple:
    return (labels, workload, seed, policy, spec, overrides or {})


def run_jobs(jobs: list[tuple]) -> list[dict[str, object]]:
    """Run simulations in parallel; output order equals input order."""
    with ProcessPoolExecutor(max_workers=os.cpu_count()) as pool:
        return list(pool.map(_run, jobs, chunksize=8))


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def group(rows: list[dict[str, object]], *keys: str) -> dict[tuple, list[dict[str, object]]]:
    groups: dict[tuple, list[dict[str, object]]] = {}
    for row in rows:
        groups.setdefault(tuple(row[key] for key in keys), []).append(row)
    return groups


def mean(rows: list[dict[str, object]], metric: str) -> float:
    return statistics.mean(float(row[metric]) for row in rows)


def bootstrap_ci(values: list[float], samples: int = 5000) -> tuple[float, float]:
    """Percentile bootstrap 95% confidence interval of the mean (fixed seed)."""
    rng = random.Random(2026)
    means = sorted(
        statistics.fmean(rng.choices(values, k=len(values))) for _ in range(samples)
    )
    return means[int(0.025 * samples)], means[int(0.975 * samples) - 1]


def paired_difference(
    first: list[dict[str, object]], second: list[dict[str, object]], metric: str
) -> tuple[float, float, float]:
    """Mean and 95% CI of first - second over runs that share a seed."""
    other = {row["seed"]: float(row[metric]) for row in second}
    values = [float(row[metric]) - other[row["seed"]] for row in first]
    low, high = bootstrap_ci(values)
    return statistics.fmean(values), low, high


def write_table(name: str, spec: str, header: list[str], body: list[list[str]], groups: int = 0) -> None:
    """Write a booktabs table to results/ and thesis/results/."""
    lines = [rf"\begin{{tabular}}{{{spec}}}", r"\toprule", " & ".join(header) + r" \\", r"\midrule"]
    for index, row in enumerate(body):
        if groups and index and index % groups == 0:
            lines.append(r"\addlinespace")
        lines.append(" & ".join(row) + r" \\")
    lines += [r"\bottomrule", r"\end{tabular}", ""]
    for directory in (RESULTS, THESIS_RESULTS):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{name}.tex").write_text("\n".join(lines), encoding="utf-8")


def plot_style():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update(
        {
            "font.size": 9,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.edgecolor": "#898781",
            "axes.grid": True,
            "axes.axisbelow": True,
            "grid.color": "#e1e0d9",
            "grid.linewidth": 0.6,
            "lines.linewidth": 1.8,
            "legend.frameon": False,
            "savefig.dpi": 200,
            "savefig.bbox": "tight",
        }
    )
    CHARTS.mkdir(parents=True, exist_ok=True)
    return plt


def plain_log(axis, ticks: tuple[float, ...], which: str = "y") -> None:
    """Logarithmic axis with ordinary numbers as tick labels."""
    from matplotlib.ticker import FixedLocator, FuncFormatter, NullLocator

    getattr(axis, f"set_{which}scale")("log")
    target = getattr(axis, f"{which}axis")
    target.set_major_locator(FixedLocator(ticks))
    target.set_minor_locator(NullLocator())
    target.set_major_formatter(FuncFormatter(lambda value, _: f"{value:g}"))
