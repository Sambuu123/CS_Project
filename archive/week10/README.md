# Resource-Aware Adaptive Batching

Research prototype for comparing fixed and adaptive batching in a local asynchronous event stream. Python 3.11+ is required. `results/pilot/` preserves the original short pilot; `results/week10/` contains the separate, measured 63-run Low/Medium/High Week 10 suite. Neither dataset is a final thesis result.

## Ubuntu setup

```bash
cd ~/Documents/CS_Project/resource-aware-batching
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
pytest -q
python -m src.smoke
```

## Short pilot

```bash
python -m src.experiment --scenario low --duration 0.75 --repeats 1 --outdir results/pilot
python -m experiments.analyze --results results/pilot --outdir results/pilot/graphs
```

## Full configured matrix

The default matrix runs five workloads, five fixed sizes plus two adaptive algorithms, and three repetitions: 105 runs at 10 seconds each, plus warm-up and drain time. The Week 10 suite ran Low, Medium, and High (63 runs; 630 seconds of timed workload) sequentially with seeds 202610–202612:

```bash
python -m src.experiment --scenario low --scenario medium --scenario high --duration 10 --repeats 3 --seed 202610 --outdir results/week10
python -m experiments.analyze --results results/week10 --outdir results/week10/graphs
```

To run all five workloads, start explicitly:

```bash
python -m src.experiment --duration 10 --repeats 3 --outdir results/full
python -m experiments.analyze --results results/full --outdir results/full/graphs
```

No long experiment runs automatically. Use `--scenario low` (the flag can be repeated), `--duration`, `--repeats`, `--seed`, `--max-wait`, and `--cpu-iterations` to configure a run. Output paths are kept separate so a full run does not overwrite the pilot.

## Implementation status

- Stages 1–2: research documents, generator, bounded asynchronous queue, fixed batching, and metrics.
- Stage 3: queue-length/growth controller with size limits, hysteresis behavior, cooldown, and adjustment log.
- Stage 4: smoothed resource-aware heuristic with explainable decisions.
- Stage 5: deterministic schedules, shared processor, resource sampling, drain/accounting, metadata, CSV export.
- Stage 6: standard-library CSV mean/std aggregation and Matplotlib comparison and timeline figures; pandas is optional and not required by the analyzer.
- `reports/WEEK10_FINAL_SUMMARY.md` and `reports/WEEK10_DEFENSE_NOTES.md` summarize the measured suite and limitations.
- `../Resource_Aware_Batching_Thesis/` contains the Mongolian Week 10 thesis working copy and compiled `main.pdf`; the original template remains separate.
- The thesis cites two verified peer-reviewed sources; the review remains preliminary and makes no novelty claim.

Latency is measured from successful queue admission (monotonic clock) through processor completion. Requested arrival rates are targets; generated and admitted rates are recorded separately. Process-level CPU/RSS and system-wide CPU/memory are distinguished. Runs drain the queue and explicitly report unfinished events.
