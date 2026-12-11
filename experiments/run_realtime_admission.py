"""Wall-clock check of admission control, real request trace and the batch cap.

Part A (overload): six admission policies on three workloads: the bursty shape,
the bursty shape while another process competes for the same CPU core from 3 s
to 10 s, and the NASA trace of 13 July 1995. Part B (no overload): RA-Opt with
the batch cap starting at 32 and at 128, and constant W = 3 ms.

All runs are interleaved in random order; the process is pinned to one core so
that the competing process really shares its CPU. Rates are scaled to the
capacity calibrated at the start. Measure: on-time rate = events finished
within 250 ms / all generated events (a rejected event is a miss).

Takes about 80 minutes for 10 seeds. Writes results/realtime_admission/.
"""

from __future__ import annotations

import argparse
import csv
import os
import random
import statistics
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from common import RESULTS, factory, make_admission, write_csv, write_table
from run_admission import RA_OPT, SIM_CAPACITY, TRACE, on_time, rejected, scale
from run_realtime import SIZES, fit
from run_realtime_cpu import median_ci, platform_profile
from streambatch import SimulationConfig, capacity_per_s, standard_workloads, trace_workload
from streambatch.realtime import calibrate, run_realtime

OUT = RESULTS / "realtime_admission"
SEEDS = tuple(range(301, 311))
OVERLOAD = {
    "none": RA_OPT, "cap_100": {**RA_OPT, "admission": ("cap", 100)}, "cap_300": {**RA_OPT, "admission": ("cap", 300)},
    "expired": {**RA_OPT, "admission": ("expired",)}, "early": {**RA_OPT, "admission": ("early",)},
    "ra_adm": {**RA_OPT, "admission": ("ra_adm",)},
}
NORMAL = {"ra_opt_32": {**RA_OPT, "batch": 32}, "ra_opt_128": RA_OPT, "fixed_W3": {"kind": "fixed", "batch": 128, "wait": 3.0}}
LABELS = {"none": "Хяналтгүй", "cap_100": "Хязгаар 100", "cap_300": "Хязгаар 300", "expired": "Хэтэрснийг хаях",
          "early": "Эрт хаях", "ra_adm": "RA-Adm"}
NAMES = {"burst": "Огцом", "hog": "Огцом + CPU өрсөлдөөн", "nasa_13": "NASA, бодит урсгал"}
HOG = ("import os,sys,time\nos.sched_setaffinity(0,{int(sys.argv[1])})\ntime.sleep(3)\n"
       "end=time.time()+7\nwhile time.time()<end: pass\n")


def report(rows: list[dict]) -> None:
    for r in rows:
        r["seed"] = int(r["seed"])
        r["on_time"], r["rejected"] = on_time(r), rejected(r)
    print("profiles:", sorted({r["profile"] for r in rows}))
    cells: dict[tuple[str, str], dict[int, dict]] = {}
    for r in rows:
        cells.setdefault((r["scenario"], r["policy"]), {})[r["seed"]] = r
    med = lambda runs, key: statistics.median(float(r[key]) for r in runs.values())
    summary, body = [], []
    for scenario in NAMES:
        for name in OVERLOAD:
            runs = cells[(scenario, name)]
            record = {"scenario": scenario, "policy": name, "runs": len(runs), "on_time": med(runs, "on_time"),
                      "on_time_min": min(r["on_time"] for r in runs.values()), "rejected": med(runs, "rejected"),
                      "p95_ms": med(runs, "p95_latency_ms"), "peak_queue": med(runs, "peak_queue_length")}
            mine = cells[(scenario, "ra_adm")]
            diffs = [mine[s]["on_time"] - runs[s]["on_time"] for s in runs if s in mine]
            record["ra_adm_minus"] = statistics.median(diffs)
            record["ci_low"], record["ci_high"] = median_ci(diffs)
            record["wins"] = sum(d > 0 for d in diffs)
            summary.append(record)
            diff = "" if name == "ra_adm" else (f'{100 * record["ra_adm_minus"]:+.1f} '
                   f'[{100 * record["ci_low"]:+.1f}; {100 * record["ci_high"]:+.1f}]')
            body.append([NAMES[scenario] if name == "none" else "", LABELS[name], f'{100 * record["on_time"]:.1f}',
                         f'{100 * record["rejected"]:.1f}', f'{record["p95_ms"]:.0f}', diff])
            print(record)
    write_csv(OUT / "overload.csv", summary)
    write_table("realtime_admission_table", "llrrrr",
                ["Нөхцөл", "Арга", r"Амжсан, \%", r"Татгалзсан, \%", "P95, мс", "RA-Adm хасах арга"], body, groups=len(OVERLOAD))
    normal = []
    for scenario in ("steady", "step", "sinusoidal"):
        for name in NORMAL:
            runs = cells[(scenario, name)]
            busy = [float(r["busy_fraction"]) * float(r["elapsed_ms"]) / int(r["completed_events"]) for r in runs.values()]
            cost = {s: float(r["mean_latency_ms"]) + 20 * b for (s, r), b in zip(runs.items(), busy)}
            normal.append({"scenario": scenario, "policy": name, "mean_ms": med(runs, "mean_latency_ms"),
                           "p95_ms": med(runs, "p95_latency_ms"), "busy_ms_per_event": statistics.median(busy),
                           "j_busy_a20": statistics.median(cost.values())})
            print(normal[-1])
    write_csv(OUT / "normal.csv", normal)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=len(SEEDS))
    parser.add_argument("--disk", type=Path, default=Path.cwd(), help="directory on a real disk, not tmpfs")
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    if args.report_only:
        with (OUT / "raw_runs.csv").open(encoding="utf-8") as file:
            report(list(csv.DictReader(file)))
        return
    core = max(os.sched_getaffinity(0))
    os.sched_setaffinity(0, {core})
    calibration, rows = [], []
    with tempfile.TemporaryDirectory(dir=args.disk, prefix=".realtime_") as temp:
        disk = Path(temp)

        def measure(phase: str) -> float:
            h, c, r2 = fit(calibrate(disk, SIZES, 40))
            calibration.append({"phase": phase, "profile": platform_profile(), "core": core, "h_ms": h, "c_ms": c, "r2": r2})
            print(calibration[-1], flush=True)
            return capacity_per_s(h, c)

        capacity = measure("before")
        base = {w.name: scale(w, capacity, w.name) for w in standard_workloads()}
        workloads = {"burst": base["bursty"], "hog": base["bursty"], "nasa_13": trace_workload(TRACE, 13, capacity)}
        workloads |= {n: base[n] for n in ("steady", "step", "sinusoidal")}
        plan = [(sc, n, s) for s in SEEDS[: args.seeds] for sc in workloads
                for n in (OVERLOAD if sc in NAMES else NORMAL)]
        random.Random(2029).shuffle(plan)
        cfg = SimulationConfig()
        for index, (scenario, name, seed) in enumerate(plan, 1):
            spec = {**OVERLOAD, **NORMAL}[name]
            hog = subprocess.Popen([sys.executable, "-c", HOG, str(core)]) if scenario == "hog" else None
            try:
                result = run_realtime(workloads[scenario], seed, factory(spec), disk, cfg, name,
                                      admission=make_admission(spec, cfg.latency_target_ms))
            finally:
                if hog:
                    hog.kill()
                    hog.wait()
            assert result.completed_events == result.stored_rows
            rows.append({"order": index, "scenario": scenario, "capacity": capacity, "profile": platform_profile(), **asdict(result)})
            write_csv(OUT / "raw_runs.csv", rows)
            print(f"{index}/{len(plan)} {scenario} {name} {seed} on_time={on_time(rows[-1]):.3f} p95={result.p95_latency_ms:.0f}", flush=True)
        measure("after")
    write_csv(OUT / "calibration_fit.csv", calibration)
    report(rows)


if __name__ == "__main__":
    main()
