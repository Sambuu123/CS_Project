# Resource-Aware Adaptive Batching

Python discrete-event prototype for the computer science capstone report.

## Run the tests

    PYTHONPATH=src python3 -m unittest discover -s tests -v

## Reproduce the experiment matrix

    PYTHONPATH=src python3 run_experiments.py

The runner writes per-run measurements to `results/raw_runs.csv`, aggregate
measurements to `results/summary.csv`, a LaTeX table to
`results/summary_table.tex`, and a plot to `Chart/performance.png`. The core
simulator uses only the Python standard library. Matplotlib is needed to
regenerate the plot.

The simulator models a single FIFO processor, batch service time, CPU busy
fraction, and event-buffer memory. Its CPU and memory metrics are simulated
estimates, not measurements from a real Flink, Spark, Kafka, or operating
system runtime.

## Compile the report in Overleaf

Upload the ZIP as a new project, select `main.tex` as the main document and
XeLaTeX as the compiler. The report uses Liberation Serif and DejaVu Sans Mono.
The bibliography is generated from `references.bib` by BibTeX. The current
report uses `report` as its document class; the supplied MUST-Thesis.cls is
retained but is not loaded by main.tex.

## Reproduce the controller trace

    PYTHONPATH=src python3 trace_controller.py

This reruns the existing bursty workload with seed 7 and records controller
settings in `results/controller_trace.csv` and `Chart/controller_trace.png`.
The original 36-run results are not overwritten.
