"""Багцлалтын аргуудыг нэг ачаалал дээр харьцуулж, ойлгомжтой харуулах үзүүлэн."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments")]

from streambatch import (  # noqa: E402
    run_simulation,
    standard_workloads,
)
from common import controller_factories  # noqa: E402


WORKLOAD_RATES = {
    "steady": "Жигд: секундэд 900 өгөгдөл",
    "step": "Нэг удаа нэмэгдэх: секундэд 500 → 1900 өгөгдөл",
    "bursty": "Гэнэт олшрох: секундэд 500 → 2500 → 600 → 2100 → 500 өгөгдөл",
    "sinusoidal": "Аажмаар ихсэж буурах: секундэд ойролцоогоор 500–1400 өгөгдөл",
}

PROPOSED = "cpu_budget"
# Слайд дээрх нэрс. Бүх 7 аргыг --all сонголтоор харна.
MAIN_METHODS = {
    "latency_only": "Саатлаар тохируулдаг",
    "fixed_128": "Тогтмол (20 мс)",
    "fixed_128_w10": "Тогтмол (10 мс)",
    PROPOSED: "Санал болгосон арга",
}
SIMILAR_PERCENT = 2.0  # үүнээс бага зөрүүг "бараг ижил" гэж бичнэ


def bar(value: float, largest: float, width: int) -> str:
    if value <= 0:
        return ""
    return "█" * max(1, round(width * value / max(largest, 1e-9)))


def bold(text: str) -> str:
    return f"\033[1;36m{text}\033[0m" if sys.stdout.isatty() else text


def print_timeline(workload, seed: int, trace: list[dict[str, object]], delay: float) -> None:
    """Санал болгосон арга секунд тутамд тохиргоогоо хэрхэн өөрчилснийг харуулна."""
    arrivals = workload.arrivals_ms(seed)
    print(bold("1. Санал болгосон арга хэрхэн ажиллаж байна вэ?"))
    print("   Дараалал ихэсвэл → багцыг томруулна")
    print("   Боловсруулагч сул бол → бага хүлээнэ, завгүй бол → удаан хүлээнэ\n")
    print(f"{'Секунд':>6} {'Ирсэн':>6} {'Завгүй':>7} {'Багц':>5} {'Хүлээх':>8}   Дараалалд хүлээж буй өгөгдөл")
    print("-" * 78)
    # Жижиг дарааллыг том мэт харуулахгүйн тулд хуваарь 100-аас багагүй.
    largest = max(100, *(int(row["queue_length"]) for row in trace))
    old_batch = None
    for second in range(int(workload.duration_s)):
        start, end = second * 1000.0, (second + 1) * 1000.0
        rows = [row for row in trace if start < float(row["time_ms"]) <= end]
        if not rows:
            continue
        last = rows[-1]
        arrived = sum(start <= value < end for value in arrivals)
        busy = sum(float(row["simulated_cpu_utilization"]) for row in rows) / len(rows)
        queue, batch = int(last["queue_length"]), int(last["target_batch_size"])
        note = f"  ← багц {old_batch}→{batch}" if old_batch not in (None, batch) else ""
        print(
            f"{second + 1:>6} {arrived:>6} {busy:>7.0%} {batch:>5} {float(last['max_wait_ms']):>5.1f} мс"
            f"   {bar(queue, largest, 24)} {queue}{bold(note) if note else ''}",
            flush=True,
        )
        old_batch = batch
        time.sleep(delay)


def print_comparison(results: dict[str, object]) -> None:
    print("\n" + bold("2. Аль арга хурдан бэ?  (саатал P95, богино багана = сайн)") + "\n")
    largest = max(result.p95_latency_ms for result in results.values())
    for name, result in sorted(results.items(), key=lambda item: item[1].p95_latency_ms):
        line = (
            f"{MAIN_METHODS[name]:<21} {result.p95_latency_ms:>7.1f} мс "
            f"{bar(result.p95_latency_ms, largest, 24):<24} завгүй {result.modeled_cpu_utilization:.1%}, "
            f"эцсийн багц {result.final_batch_size}"
        )
        print(bold(line) if name == PROPOSED else line)
    print("\nP95: 100 өгөгдлийн 95 нь үүнээс ихгүй хугацаанд боловсруулагдаж дууссан.")

    print("\n" + bold("3. Дүгнэлт: санал болгосон аргын саатлыг бусадтай харьцуулбал") + "\n")
    ours = results[PROPOSED].p95_latency_ms
    for name, result in results.items():
        if name == PROPOSED:
            continue
        change = 100 * (ours - result.p95_latency_ms) / result.p95_latency_ms
        if abs(change) < SIMILAR_PERCENT:
            verdict = f"=  бараг ижил (зөрүү {abs(change):.1f}%)"
        elif change < 0:
            verdict = f"✓  {-change:.1f}%-иар бага (сайн)"
        else:
            verdict = f"✗  {change:.1f}%-иар их (муу)"
        print(f"   {MAIN_METHODS[name]:<22} {verdict}")


def print_simple_demo(workload_name: str, seed: int = 7, delay: float = 0.0) -> None:
    workload = next(w for w in standard_workloads() if w.name == workload_name)
    factories = controller_factories()
    trace: list[dict[str, object]] = []
    results = {
        name: run_simulation(
            workload, seed, factories[name], policy_name=name,
            controller_trace=trace if name == PROPOSED else None,
        )
        for name in MAIN_METHODS
    }
    print("\n" + bold(WORKLOAD_RATES[workload_name]))
    print(f"Симуляц, {workload.duration_s:g} секунд, нэг давталт (seed {seed})\n")
    print_timeline(workload, seed, trace, delay)
    print_comparison(results)
    print()


def print_demo(workload_name: str, seed: int = 7) -> None:
    """Бүх 7 аргын дэлгэрэнгүй хүснэгт (--all)."""
    workload = next(w for w in standard_workloads() if w.name == workload_name)
    print(f"Ачаалал: {workload.name} — {WORKLOAD_RATES[workload.name]}")
    print(f"Үрийн утга: {seed}; урсгалын хугацаа: {workload.duration_s:g} s")
    print("CPU, санах ой нь симуляцийн загварчилсан хэмжүүр.")
    factories = controller_factories()
    headings = (
        "Арга", "Орж ирэх хурд", "Оргил queue", "Зорилтот batch", "Дундаж бодит batch",
        "Хүлээлт ms", "Загвар CPU", "Загвар memory", "Сүүлийн шийдвэр", "Throughput", "P95 ms",
    )
    print(" | ".join(headings))
    print("-" * 176)
    for policy, factory in factories.items():
        trace: list[dict[str, object]] = []
        result = run_simulation(workload, seed, factory, policy_name=policy, controller_trace=trace)
        last = trace[-1]
        observed_rate = result.generated_events / workload.duration_s
        row = (
            policy,
            f"{observed_rate:.1f} event/s",
            str(result.peak_queue_length),
            str(result.final_batch_size),
            f"{result.mean_batch_size:.2f}",
            f"{result.final_max_wait_ms:g}",
            f"{100 * result.modeled_cpu_utilization:.1f}%",
            f"{result.peak_modeled_memory_bytes:,} B",
            str(last["decision"]),
            f"{result.streaming_throughput_per_s:.1f} event/s",
            f"{result.p95_latency_ms:.1f}",
        )
        print(" | ".join(row))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workload", nargs="?", choices=sorted(WORKLOAD_RATES))
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--all", action="store_true", help="бүх 7 аргын дэлгэрэнгүй хүснэгт")
    parser.add_argument("--delay", type=float, default=0.3, help="мөр хоорондын зогсолт, секунд")
    args = parser.parse_args()
    if args.delay < 0:
        parser.error("--delay сөрөг байж болохгүй")
    name = args.workload
    if name is None:
        choices = sorted(WORKLOAD_RATES)
        print("Ачааллаа сонгоно уу:")
        for index, item in enumerate(choices, 1):
            print(f"  {index}. {item} — {WORKLOAD_RATES[item]}")
        try:
            selected = int(input("Сонголт [1-4]: "))
            name = choices[selected - 1]
        except (ValueError, IndexError):
            parser.error("1-4 хооронд бүхэл тоо сонгоно уу")
    if args.all:
        print_demo(name, args.seed)
    else:
        print_simple_demo(name, args.seed, args.delay if sys.stdout.isatty() else 0.0)


if __name__ == "__main__":
    main()
