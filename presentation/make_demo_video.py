"""Render the <2 minute demo video (1920x1080, silent, Mongolian captions).

Every chart is drawn from the project's own simulator and result files, so the
video shows the real program and real numbers:

    PYTHONPATH=src python3 presentation/make_demo_video.py   # writes presentation/demo_video.mp4

Needs matplotlib and ffmpeg (libx264). Rendering takes a few minutes.
"""

from __future__ import annotations

import csv
import math
import statistics
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments")]

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from common import POLICIES, factory  # noqa: E402
from streambatch import (  # noqa: E402
    AdaptiveConfig, OptimalWaitController, SimulationConfig, optimal_wait_ms, run_simulation,
    standard_workloads,
)

FPS = 24
W, H = 1920, 1080
OUTPUT = ROOT / "presentation" / "demo_video.mp4"
RESULTS = ROOT / "results"

BG = "#faf9f5"
INK = "#1f1e1d"
MUTED = "#73726c"
GRID = "#e1e0d9"
C_LAT = "#2a78d6"     # latency-only baseline
C_FIX = "#eb6834"     # fixed 128/10
C_RA = "#4a3aa7"      # RA-CPU
C_OPT = "#1baf7a"     # RA-Opt
CFG = SimulationConfig()
H_MS, C_MS = CFG.batch_overhead_ms, CFG.per_event_service_ms

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 20, "axes.edgecolor": "#898781",
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
    "grid.color": GRID, "axes.facecolor": BG, "figure.facecolor": BG, "text.color": INK,
    "axes.labelcolor": INK, "xtick.color": MUTED, "ytick.color": MUTED, "lines.linewidth": 3,
})


def ease(p: float) -> float:
    p = min(1.0, max(0.0, p))
    return p * p * (3 - 2 * p)


def window(p: float, start: float, end: float) -> float:
    """Progress of p inside [start, end], clipped to [0, 1]."""
    return min(1.0, max(0.0, (p - start) / (end - start)))


def caption(fig, text: str, alpha: float = 1.0) -> None:
    fig.text(0.5, 0.045, text, ha="center", va="center", fontsize=23, color=INK, alpha=alpha,
             bbox=dict(boxstyle="round,pad=0.6", facecolor="white", edgecolor=GRID, alpha=0.95 * alpha))


def header(fig, number: int, title: str) -> None:
    fig.text(0.04, 0.93, f"{number}", fontsize=30, color="white", fontweight="bold", va="center", ha="center",
             bbox=dict(boxstyle="circle,pad=0.35", facecolor=C_RA, edgecolor="none"))
    fig.text(0.07, 0.93, title, fontsize=36, fontweight="bold", va="center")


# ---------------------------------------------------------------- data

def load_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as file:
        return list(csv.DictReader(file))


def bursty_traces() -> dict[str, dict]:
    workload = standard_workloads()[2]
    seed = 101
    arrivals = workload.arrivals_ms(seed)
    bins = [0] * 150
    for t in arrivals:
        bins[min(149, int(t // 100))] += 1
    out = {"rate": [10 * b for b in bins], "times": [i / 10 for i in range(150)]}
    for name in ("latency_only", "fixed_128_w10", "cpu_budget"):
        trace: list[dict] = []
        result = run_simulation(workload, seed, factory(POLICIES[name]), controller_trace=trace)
        out[name] = {
            "t": [r["time_ms"] / 1000 for r in trace],
            "queue": [r["queue_length"] for r in trace],
            "batch": [r["target_batch_size"] for r in trace],
            "wait": [r["max_wait_ms"] for r in trace],
            "p95": result.p95_latency_ms,
        }
    return out


class _Recording(OptimalWaitController):
    def update(self, snapshot):  # type: ignore[override]
        config = super().update(snapshot)
        self.history.append((snapshot.now_ms / 1000, self.model.rate_per_ms or 0.0, config.max_wait_ms))
        return config


def ra_opt_trace() -> dict:
    workload = standard_workloads()[3]
    controller = _Recording(AdaptiveConfig(32, 20.0), CFG.memory_budget_bytes, cpu_weight=20.0)
    controller.history = []
    run_simulation(workload, 101, lambda c: controller)
    hist = [h for h in controller.history if h[0] <= 15]
    def true_rate(t: float) -> float:
        for s in workload.segments:
            if s.start_s <= t < s.end_s:
                return s.rate_per_s / 1000
        return 0.0
    return {
        "t": [h[0] for h in hist], "rate_hat": [1000 * h[1] for h in hist], "wait": [h[2] for h in hist],
        "true_rate": [1000 * true_rate(h[0] - 0.05) for h in hist],
        "true_wait": [max(2.0, optimal_wait_ms(true_rate(h[0] - 0.05), H_MS, C_MS, 20.0)) for h in hist],
    }


def cost_curve() -> dict:
    rows = [r for r in load_csv(RESULTS / "optimal" / "latency_model.csv") if r["rate"] == "900"]
    alpha, lam = 20.0, 0.9
    def j(w: float) -> float:
        x = 1 + lam * w
        return (w + lam * w * w / 2) / x + H_MS + C_MS * (x + (x - 1) / x) + alpha * (C_MS + H_MS / x)
    xs = [w / 10 for w in range(15, 401)]
    return {
        "xs": xs, "ys": [j(x) for x in xs],
        "sim_w": [float(r["wait_ms"]) for r in rows],
        "sim_j": [float(r["simulated_latency"]) + alpha * float(r["simulated_cpu_per_event"]) for r in rows],
        "w_star": optimal_wait_ms(lam, H_MS, C_MS, alpha),
    }


GEN_LABELS = {
    "latency_only": "Сааталд суурилсан", "fixed_128": "Тогтмол 128/20", "das": "Das (тогтмол цэг)",
    "cpu_budget": "RA-CPU", "clipper": "Clipper (AIMD)", "fixed_128_w10": "Тогтмол 128/10", "ra_opt": "RA-Opt",
}


def generalization() -> dict:
    rows = {r["policy"]: r for r in load_csv(RESULTS / "generalization" / "overall.csv")}
    order = sorted(GEN_LABELS, key=lambda k: -float(rows[k]["mean_regret"]))
    verdict = load_csv(RESULTS / "confirm_batchcap" / "verdict.csv")[0]
    return {
        "labels": [GEN_LABELS[k] for k in order], "keys": order,
        "regret": [100 * float(rows[k]["mean_regret"]) for k in order],
        "ra_best": rows["ra_opt"]["best_cost_cells"], "ra_max": 100 * float(rows["ra_opt"]["max_regret"]),
        "confirm": f'{verdict["significantly_better"]}/{verdict["cells"]}', "worse": verdict["worse_cells"],
    }


def demo_lines() -> list[str]:
    run = subprocess.run([sys.executable, str(ROOT / "demo.py"), "bursty", "--delay", "0"],
                         capture_output=True, text=True, check=True, cwd=ROOT)
    return run.stdout.rstrip("\n").split("\n")


def headline_numbers() -> dict[str, str]:
    raw = load_csv(RESULTS / "raw_runs.csv")
    def p95(workload: str, policy: str) -> float:
        return statistics.fmean(float(r["p95_latency_ms"]) for r in raw
                                if r["workload"] == workload and r["policy"] == policy)
    improvement = 100 * (1 - p95("bursty", "cpu_budget") / p95("bursty", "latency_only"))
    vs_fixed = 100 * (1 - p95("bursty", "cpu_budget") / p95("bursty", "fixed_128"))
    regret = max(float(r["regret"]) for r in load_csv(RESULTS / "optimal" / "wstar.csv"))
    sim = load_csv(RESULTS / "optimal" / "comparison.csv")
    gains = [100 * (1 - float(r["j_ra_opt"]) / float(r["j_cpu_budget"])) for r in sim]
    numbers = {
        "improvement": f"{improvement:.1f}%", "vs_fixed": f"{abs(vs_fixed):.1f}%",
        "regret": f"{100 * regret:.2f}%", "gain_max": f"{max(gains):.0f}%",
        "gain_count": f"{sum(g > 0 for g in gains)}/{len(gains)}",
    }
    tests = RESULTS / "test_output.txt"
    numbers["tests"] = next((line.split()[1] for line in tests.read_text().splitlines() if line.startswith("Ran ")), "?")
    overview_path = RESULTS / "realtime_optimal" / "robust_overview.csv"
    if overview_path.exists():
        rows = {r["policy"]: r for r in load_csv(overview_path) if r["workload"] == "steady"}
        busy = 1 - float(rows["fixed_W20"]["busy_ms_per_event"]) / float(rows["fixed_W2"]["busy_ms_per_event"])
        cpu = 1 - float(rows["fixed_W20"]["cpu_ms_per_event"]) / float(rows["fixed_W2"]["cpu_ms_per_event"])
        runs = len(list(RESULTS.glob("realtime_optimal/**/raw_runs.csv")))
        numbers["real_busy"] = f"{100 * busy:.0f}%"
        numbers["real_cpu"] = f"{100 * cpu:.0f}%"
        numbers["real_runs"] = str(280 * runs)
    return numbers


# ---------------------------------------------------------------- scenes

def scene_title(fig, p: float, data: dict) -> None:
    a = ease(window(p, 0, 0.35))
    fig.text(0.5, 0.64, "Бодит цагийн өгөгдлийн урсгал боловсруулахад\nнөөцийн төлөвт тулгуурласан\nдасан зохицох багцлалт",
             ha="center", va="center", fontsize=42, fontweight="bold", alpha=a, linespacing=1.45, color=INK)
    fig.text(0.5, 0.41, "Resource-Aware Adaptive Batching for Real-Time Data Stream Processing",
             ha="center", fontsize=26, color=MUTED, alpha=a)
    b = ease(window(p, 0.3, 0.6))
    c = ease(window(p, 0.5, 0.8))
    fig.text(0.5, 0.18, "Асуудал  →  арга  →  симуляц  →  RA-Opt  →  програм  →  шинэ туршилт  →  үр дүн",
             ha="center", fontsize=21, color=MUTED, alpha=c)
    fig.text(0.5, 0.29, "Компьютерын ухааны төсөл  ·  ШУТИС  ·  2026", ha="center", fontsize=26, color=C_RA, alpha=b)


def scene_problem(fig, p: float, data: dict) -> None:
    header(fig, 1, "Асуудал: багцын хэмжээ B ба хүлээх хугацаа W")
    ax = fig.add_axes([0.08, 0.2, 0.38, 0.6])
    lam = 0.9
    xs = [w / 4 for w in range(4, 161)]
    def lat(w):
        x = 1 + lam * w
        return (w + lam * w * w / 2) / x + H_MS + C_MS * (x + (x - 1) / x)
    def cpu(w):
        return 100 * (lam * C_MS + lam * H_MS / (1 + lam * w))
    n = max(2, int(len(xs) * ease(window(p, 0.0, 0.5))))
    ax.plot(xs[:n], [lat(x) for x in xs[:n]], color=C_LAT, label="Дундаж саатал (мс)")
    ax2 = ax.twinx()
    ax2.plot(xs[:n], [cpu(x) for x in xs[:n]], color=C_FIX, label="CPU завгүй (%)")
    ax.set_xlim(0, 40); ax.set_ylim(0, 45); ax2.set_ylim(40, 100)
    ax2.spines["right"].set_visible(True); ax2.grid(False)
    ax.set_xlabel("Хүлээх хугацаа W (мс)")
    ax.set_ylabel("Саатал (мс)", color=C_LAT); ax2.set_ylabel("CPU завгүй (%)", color=C_FIX)
    ax.set_title("900 бичлэг/с: нэгийг сайжруулахад нөгөө нь мууддаг", fontsize=20, color=MUTED, pad=16)
    bullets = [
        ("Өгөгдлийг бичлэг бүрээр биш,\n    багцаар боловсруулна", INK),
        ("Бага W → саатал бага, гэхдээ\n    олон жижиг багц = CPU их", C_LAT),
        ("Их W → CPU хэмнэнэ,\n    гэхдээ саатал өснө", C_FIX),
        ("Ачаалал өөрчлөгдөхөд тогтмол\n    B, W оновчгүй болно", INK),
        ("Зорилго: B, W-г нөөцийн төлөвөөр\n    автоматаар тохируулах", C_RA),
    ]
    for i, (text, color) in enumerate(bullets):
        a = ease(window(p, 0.15 + 0.13 * i, 0.27 + 0.13 * i))
        fig.text(0.56, 0.78 - 0.13 * i, "•  " + text, fontsize=24, color=color, alpha=a, va="top",
                 fontweight="bold" if i == 4 else "normal")


def scene_simulation(fig, p: float, data: dict) -> None:
    header(fig, 2, "Симуляц: огцом ачаалал, 3 аргыг харьцуулах")
    tr = data["bursty"]
    now = 15 * ease(window(p, 0.03, 0.85))
    top = fig.add_axes([0.1, 0.6, 0.57, 0.24])
    k = max(1, int(now * 10))
    top.fill_between(tr["times"][:k], tr["rate"][:k], color="#c3c2b7", alpha=0.8, step="post")
    top.axhline(2018, color=INK, linestyle="--", linewidth=2)
    top.text(0.2, 2150, "хүчин чадал ≈ 2018 бичлэг/с (B=128)", fontsize=17, color=INK)
    top.set_xlim(0, 15); top.set_ylim(0, 3000); top.set_ylabel("Ирэх хурд\n(бичлэг/с)", fontsize=18)
    top.tick_params(labelbottom=False)
    bot = fig.add_axes([0.1, 0.17, 0.57, 0.4])
    styles = (("latency_only", C_LAT, "Сааталд суурилсан"), ("fixed_128_w10", C_FIX, "Тогтмол 128/10"),
              ("cpu_budget", C_RA, "RA-CPU (санал болгосон)"))
    for name, color, label in styles:
        t = tr[name]["t"]
        j = sum(1 for x in t if x <= now)
        bot.plot(t[:j], tr[name]["queue"][:j], color=color, label=label)
    bot.set_xlim(0, 15); bot.set_ylim(0, max(max(tr[n]["queue"]) for n, _, _ in styles) * 1.1)
    bot.set_xlabel("Хугацаа (с)"); bot.set_ylabel("Дараалалд хүлээж буй\nбичлэг", fontsize=18)
    bot.legend(loc="upper left", fontsize=18, frameon=False)
    # live controller state
    fig.text(0.71, 0.8, f"t = {now:4.1f} с", fontsize=30, fontweight="bold", family="DejaVu Sans Mono")
    for i, (name, color, label) in enumerate(styles):
        t = tr[name]["t"]
        j = max(0, sum(1 for x in t if x <= now) - 1)
        fig.text(0.71, 0.68 - 0.12 * i, label, fontsize=22, color=color, fontweight="bold")
        fig.text(0.71, 0.635 - 0.12 * i, f"B = {tr[name]['batch'][j]:3d}    W = {tr[name]['wait'][j]:5.1f} мс",
                 fontsize=22, family="DejaVu Sans Mono")
    a = ease(window(p, 0.85, 0.92))
    if a > 0:
        fig.text(0.71, 0.27, "P95 саатал:", fontsize=24, alpha=a, fontweight="bold")
        for i, (name, color, label) in enumerate(styles):
            fig.text(0.71, 0.22 - 0.05 * i, f"{label.split(' (')[0]:<18}{tr[name]['p95']:7.0f} мс",
                     fontsize=21, color=color, alpha=a, family="DejaVu Sans Mono")
    if p < 0.4:
        caption(fig, "Ачаалал хүчин чадлаас давахад дараалал өснө (бүх аргад ижил урсгал)")
    elif p < 0.85:
        caption(fig, "Сааталд суурилсан арга багцаа 8 болгож жижигрүүлээд хүчин чадлаа алддаг")
    else:
        caption(fig, "RA-CPU багцыг 128 болгож, сайн тогтмол тохиргоотой бараг ижил үр дүн өгнө")


def scene_ra_opt(fig, p: float, data: dict) -> None:
    header(fig, 3, "Шинэ арга RA-Opt: оновчтой W-г томьёогоор тооцох")
    cc = data["cost"]
    if p < 0.45:
        q = p / 0.45
        fig.text(0.06, 0.76, r"$J(W)=\bar L(W)+\alpha\,\bar e(W)$", fontsize=36)
        fig.text(0.06, 0.69, "дундаж саатал + α × нэг бичлэгийн CPU хугацаа", fontsize=21, color=MUTED)
        a = ease(window(q, 0.15, 0.4))
        fig.text(0.06, 0.53, r"$x^*=\sqrt{\dfrac{2\lambda(\alpha h-c)-1}{1+2\lambda c}}$", fontsize=36, alpha=a)
        fig.text(0.06, 0.40, r"$W^*=\dfrac{x^*-1}{\lambda}$", fontsize=36, alpha=a)
        fig.text(0.06, 0.31, "renewal-reward аргаар гаргасан хаалттай томьёо", fontsize=21, color=MUTED, alpha=a)
        ax = fig.add_axes([0.58, 0.2, 0.37, 0.6])
        n = max(2, int(len(cc["xs"]) * ease(window(q, 0.1, 0.6))))
        ax.plot(cc["xs"][:n], cc["ys"][:n], color=C_OPT, label="томьёо")
        b = ease(window(q, 0.5, 0.75))
        ax.scatter(cc["sim_w"], cc["sim_j"], color=INK, s=70, zorder=3, alpha=b, label="симуляц")
        c = ease(window(q, 0.7, 0.9))
        ax.axvline(cc["w_star"], color=C_RA, linestyle="--", alpha=c)
        ax.text(cc["w_star"] + 0.8, max(cc["ys"]) * 0.97, f"W* = {cc['w_star']:.1f} мс", color=C_RA, fontsize=22, alpha=c)
        ax.set_xlim(0, 40); ax.set_ylim(min(cc["ys"]) * 0.9, max(cc["ys"]) * 1.02)
        ax.set_xlabel("W (мс)"); ax.set_ylabel("Зардал J (мс)")
        ax.set_title("λ = 900 бичлэг/с, α = 20", fontsize=20, color=MUTED)
        ax.legend(loc="lower right", fontsize=18, frameon=False)
        caption(fig, "Онол (шугам) ба симуляц (цэг) таарч байна: W*-ийн алдагдал 0.07%-иас бага")
    else:
        q = (p - 0.45) / 0.55
        tr = data["opt"]
        now = 15 * ease(window(q, 0.02, 0.9))
        j = sum(1 for t in tr["t"] if t <= now)
        top = fig.add_axes([0.07, 0.52, 0.86, 0.3])
        top.plot(tr["t"][:j], tr["true_rate"][:j], color=MUTED, linestyle="--", label="бодит хурд")
        top.plot(tr["t"][:j], tr["rate_hat"][:j], color=C_OPT, label="RA-Opt-ийн үнэлгээ λ̂")
        top.set_xlim(0, 15); top.set_ylim(0, 1600); top.set_ylabel("бичлэг/с", fontsize=18)
        top.tick_params(labelbottom=False); top.legend(loc="upper right", fontsize=18, frameon=False)
        top.set_title("Синусоид ачаалал: хурд аажим өөрчлөгдөнө", fontsize=20, color=MUTED)
        bot = fig.add_axes([0.07, 0.17, 0.86, 0.3])
        bot.plot(tr["t"][:j], tr["true_wait"][:j], color=MUTED, linestyle="--", label="онолын W*(λ)")
        bot.plot(tr["t"][:j], tr["wait"][:j], color=C_RA, label="RA-Opt-ийн сонгосон W")
        bot.set_xlim(0, 15); bot.set_ylim(0, 22); bot.set_ylabel("W (мс)", fontsize=18)
        bot.set_xlabel("Хугацаа (с)"); bot.legend(loc="upper right", fontsize=18, frameon=False)
        caption(fig, "Хурдыг ажиллах явцад үнэлж, W-г 100 мс тутам томьёогоор тооцно")


def scene_terminal(fig, p: float, data: dict) -> None:
    header(fig, 4, "Ажиллаж буй програм:  python3 demo.py bursty")
    lines = ["$ python3 demo.py bursty"] + data["demo"]
    split = next(i for i, line in enumerate(lines) if line.startswith("2."))
    first = p < 0.55
    page = lines[:split] if first else lines[split:]
    q = window(p, 0.02, 0.4) if first else window(p, 0.57, 0.8)
    ax = fig.add_axes([0.04, 0.13, 0.92, 0.75])
    ax.set_xlim(0, 1); ax.set_ylim(0, 1); ax.axis("off")
    ax.add_patch(plt.Rectangle((0, 0), 1, 1, color="#1f1e1d", transform=ax.transAxes))
    shown = int(len(page) * ease(q)) + 1
    step = 0.95 / max(len(page), 14)
    size = 17 if first else 23
    for i, line in enumerate(page[:shown]):
        color = "#f2f1ec"
        if line.startswith("$"):
            color = "#9be3c0"
        elif line[:2].strip()[:1].isdigit() and "." in line[:3]:
            color = "#c9b8ff"
        elif "←" in line or "✓" in line:
            color = "#ffd36b"
        ax.text(0.015, 0.95 - step * i, line, family="DejaVu Sans Mono", fontsize=size, color=color, va="baseline")
    if first:
        caption(fig, "4-р секундэд дараалал өсөхөд арга багцаа 32 → 128 болгож, хүлээх хугацааг уртасгана")
    else:
        caption(fig, "Сааталд суурилсан аргаас P95 саатал 60%-иар бага, сайн тогтмол тохиргоотой бараг ижил")


def scene_generalization(fig, p: float, data: dict) -> None:
    header(fig, 5, "Шинэ туршилт: урьд хараагүй 16 нөхцөл")
    g = data["gen"]
    ax = fig.add_axes([0.17, 0.2, 0.38, 0.6])
    grow = ease(window(p, 0.05, 0.45))
    colors = [C_OPT if k == "ra_opt" else ("#a8a69d" if k != "clipper" and k != "das" else C_FIX) for k in g["keys"]]
    ys = list(range(len(g["labels"])))
    ax.barh(ys, [v * grow for v in g["regret"]], color=colors, height=0.62)
    for y, v in zip(ys, g["regret"]):
        if grow > 0.95:
            ax.text(v + 1.5, y, f"{v:.1f}%", va="center", fontsize=20, fontweight="bold",
                    color=C_OPT if g["keys"][y] == "ra_opt" else INK)
    ax.set_yticks(ys, g["labels"], fontsize=20)
    for tick, key in zip(ax.get_yticklabels(), g["keys"]):
        if key == "ra_opt":
            tick.set_color(C_OPT); tick.set_fontweight("bold")
    ax.set_xlim(0, 100); ax.grid(axis="y", visible=False)
    ax.set_xlabel("Хамгийн сайн тогтмол W-ээс илүү зардал (дундаж %)", fontsize=18)
    ax.set_title("4 ачааллын хэлбэр × 4 зардлын тохиргоо, дахин тааруулаагүй", fontsize=19, color=MUTED, pad=14)
    cards = [
        (f"{g['ra_best']}/16", "нөхцөлд RA-Opt\nхамгийн бага зардалтай", C_OPT),
        (g["confirm"], f"шинэ seed-ээр батлагдсан\nсайжруулалт, муудсан нь {g['worse']}", C_RA),
        ("8–28%", "RA-Opt-CPU: бодит CPU\nзардал бага (320 хэмжилт)", C_FIX),
    ]
    for i, (big, small, color) in enumerate(cards):
        a = ease(window(p, 0.45 + 0.12 * i, 0.57 + 0.12 * i))
        cx = fig.add_axes([0.6, 0.6 - 0.21 * i, 0.36, 0.18]); cx.axis("off")
        cx.add_patch(plt.Rectangle((0, 0), 1, 1, facecolor="white", edgecolor=GRID, linewidth=2, alpha=a,
                                   transform=cx.transAxes))
        cx.text(0.06, 0.5, big, va="center", fontsize=42, fontweight="bold", color=color, alpha=a)
        cx.text(0.46, 0.5, small, va="center", fontsize=17, color=INK, alpha=a, linespacing=1.3)
    if p < 0.5:
        caption(fig, "Clipper (AIMD), Das нарын нийтлэгдсэн аргуудтай ижил нөхцөлд харьцуулав")
    else:
        caption(fig, f"RA-Opt дунджаар 0.5%, хамгийн ихдээ {g['ra_max']:.1f}%: зардлын h, c-г өөрөө үнэлдэг учраас")


def scene_results(fig, p: float, data: dict) -> None:
    header(fig, 6, "Тоон үр дүн")
    n = data["numbers"]
    cards = [
        (n["improvement"], "P95 саатлын бууралт\n(огцом ачаалал, сааталд суурилсан\nсуурь аргатай харьцуулахад)", C_RA),
        (n["vs_fixed"], "тогтмол 128/20-той зөрүү:\nсайн тогтмол тохиргоог\nдавдаггүй (шударга дүгнэлт)", MUTED),
        (n["regret"], "W* томьёоны алдагдал\n(симуляцаар хайсан\nхамгийн сайн утгатай)", C_OPT),
        (n["gain_count"], f"симуляцид RA-Opt RA-CPU-ээс\nбага зардалтай\n(хамгийн их {n['gain_max']})", C_OPT),
    ]
    if "real_busy" in n:
        cards.append((f"{n['real_busy']} / {n['real_cpu']}", f"бодит дискэнд, {n['real_runs']} хэмжилт:\nW 2→20 мс үед завгүй / CPU\nбууралт (зардал = I/O хүлээлт)", C_FIX))
    cards.append((n["tests"], "нэгж тест, кодын\nхамралт 99%,\nүр дүн давтагддаг", INK))
    cols = 3
    for i, (big, small, color) in enumerate(cards):
        a = ease(window(p, 0.05 + 0.1 * i, 0.15 + 0.1 * i))
        x = 0.07 + (i % cols) * 0.3
        y = 0.52 - (i // cols) * 0.33
        ax = fig.add_axes([x, y, 0.27, 0.3]); ax.axis("off")
        ax.add_patch(plt.Rectangle((0, 0), 1, 1, facecolor="white", edgecolor=GRID, linewidth=2, alpha=a,
                                   transform=ax.transAxes))
        ax.text(0.5, 0.7, big, ha="center", va="center", fontsize=54, fontweight="bold", color=color, alpha=a)
        ax.text(0.5, 0.27, small, ha="center", va="center", fontsize=18, color=INK, alpha=a, linespacing=1.3)


def scene_conclusion(fig, p: float, data: dict) -> None:
    header(fig, 7, "Дүгнэлт")
    bullets = [
        "Хуримтлалын үед B-г томруулах ёстой; жижигрүүлбэл хүчин чадал алдагдана",
        "W нь саатал ба CPU-ийн солилцоог тодорхойлно: W* томьёогоор шууд тооцогдоно",
        "Дасан зохицох арга ачаалал урьдчилан мэдэгдэхгүй үед хамгийн ашигтай",
        "Сайн сонгосон тогтмол тохиргоог ерөнхийдөө давдаггүй",
        "RA-Opt урьд хараагүй 16 нөхцөлд хамгийн сайн тогтмол W-ээс дунджаар 0.5% л зөрсөн",
        "Бодит системд хүлээх нь зөвхөн CPU-ийг хэмнэнэ: RA-Opt-CPU үүнийг хэмжиж тооцдог",
        "Цаашид: Flink/Spark дээр турших, P95-ын загвар, олон боловсруулагч",
    ]
    for i, text in enumerate(bullets):
        a = ease(window(p, 0.05 + 0.1 * i, 0.15 + 0.1 * i))
        fig.text(0.06, 0.79 - 0.095 * i, f"{i + 1}.  {text}", fontsize=25, alpha=a)
    a = ease(window(p, 0.8, 0.95))
    fig.text(0.5, 0.1, "Баярлалаа", ha="center", fontsize=40, fontweight="bold", color=C_RA, alpha=a)


SCENES = [
    (scene_title, 5), (scene_problem, 12), (scene_simulation, 24), (scene_ra_opt, 23),
    (scene_terminal, 18), (scene_generalization, 16), (scene_results, 11), (scene_conclusion, 9),
]


def preview(data: dict, directory: Path) -> None:
    """Write a few still frames per scene for checking the layout."""
    fig = plt.figure(figsize=(W / 100, H / 100), dpi=100)
    for index, (scene, _) in enumerate(SCENES):
        for p in (0.3, 0.45, 0.6, 1.0):
            fig.clf()
            scene(fig, p, data)
            fig.savefig(directory / f"scene{index + 1}_{int(p * 100):03d}.png", dpi=50)


def main() -> None:
    data = {"bursty": bursty_traces(), "opt": ra_opt_trace(), "cost": cost_curve(),
            "demo": demo_lines(), "numbers": headline_numbers(),
            "gen": generalization()}
    if len(sys.argv) > 2 and sys.argv[1] == "--preview":
        preview(data, Path(sys.argv[2]))
        return
    total = sum(d for _, d in SCENES)
    assert total <= 120, total
    print(f"rendering {total} s at {FPS} fps ...", flush=True)
    fig = plt.figure(figsize=(W / 100, H / 100), dpi=100)
    ffmpeg = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}",
         "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
         "-preset", "medium", "-movflags", "+faststart", str(OUTPUT)],
        stdin=subprocess.PIPE,
    )
    for index, (scene, seconds) in enumerate(SCENES):
        frames = int(seconds * FPS)
        for f in range(frames):
            fig.clf()
            scene(fig, f / max(1, frames - 1), data)
            done = (sum(d for _, d in SCENES[:index]) + seconds * f / max(1, frames - 1)) / total
            fig.patches.append(plt.Rectangle((0, 0), done, 0.006, transform=fig.transFigure,
                                             facecolor=C_RA, alpha=0.6, figure=fig))
            fig.canvas.draw()
            ffmpeg.stdin.write(fig.canvas.buffer_rgba())
        print(f"  {scene.__name__} done", flush=True)
    ffmpeg.stdin.close()
    if ffmpeg.wait() != 0:
        raise SystemExit("ffmpeg failed")
    print(f"wrote {OUTPUT}")


if __name__ == "__main__":
    main()
