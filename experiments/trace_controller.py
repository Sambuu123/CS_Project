"""Record RA and RA-CPU decisions on the bursty workload (one evaluation seed)."""

from __future__ import annotations

from common import CHARTS, COLORS, EVAL_SEEDS, POLICIES, POLICY_NAMES, RESULTS, factory, plot_style, write_csv
from streambatch import run_simulation, standard_workloads


def main() -> None:
    workload = next(w for w in standard_workloads() if w.name == "bursty")
    traces: dict[str, list[dict[str, object]]] = {}
    for name in ("resource_aware", "cpu_budget"):
        trace: list[dict[str, object]] = []
        run_simulation(workload, EVAL_SEEDS[0], factory(POLICIES[name]), policy_name=name, controller_trace=trace)
        traces[name] = trace
    write_csv(RESULTS / "controller_trace.csv", [{"policy": n, **row} for n, t in traces.items() for row in t])
    plt = plot_style()
    fig, axes = plt.subplots(3, 1, sharex=True, figsize=(8, 5.6), layout="constrained")
    panels = (
        ("queue_length", "Дараалал"),
        ("target_batch_size", "Зорилтот багц B"),
        ("max_wait_ms", "Хүлээлт W (мс)"),
    )
    for axis, (column, label) in zip(axes, panels):
        for name, trace in traces.items():
            axis.step([row["time_ms"] / 1000 for row in trace], [row[column] for row in trace],
                      where="post", color=COLORS[name], label=POLICY_NAMES[name])
        axis.set_ylabel(label)
    axes[0].legend(ncols=2)
    axes[-1].set_xlabel("Симуляцийн хугацаа (секунд)")
    fig.savefig(CHARTS / "controller_trace.png")
    plt.close(fig)


if __name__ == "__main__":
    main()
