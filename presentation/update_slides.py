"""Build CS_1Tailan_slide_v2.pptx from CS_1Tailan_slide.pptx (stays at 12 slides).

Removes the two overview slides that repeat later content, adds an RA-Opt
theory slide and an RA-Opt wall-clock slide (native charts, numbers read from
results/), and updates the goal, demo and conclusion slides.

    .venv/bin/python3 presentation/update_slides.py
"""

from __future__ import annotations

import csv
import statistics
import sys
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData, XyChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_LABEL_POSITION, XL_MARKER_STYLE
from pptx.util import Emu, Pt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from streambatch import optimal_wait_ms  # noqa: E402

SOURCE = ROOT / "presentation" / "CS_1Tailan_slide.pptx"
TARGET = ROOT / "presentation" / "CS_1Tailan_slide_v2.pptx"
NAVY, BLUE, GRAY, INK, MUTED = (RGBColor.from_string(c) for c in ("1F3864", "1F4E8C", "8C8C8C", "000000", "7F7F7F"))
LEFT = Emu(640080)
H_MS, C_MS = 2.0, 0.48


def load(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as file:
        return list(csv.DictReader(file))


def text_box(slide, x, y, w, h, paragraphs, size=16, bullets=False, color=INK, bold_first=False):
    """paragraphs: list of str or list of (text, bold) run lists."""
    box = slide.shapes.add_textbox(x, y, w, h)
    frame = box.text_frame
    frame.word_wrap = True
    for side in ("left", "top", "right", "bottom"):
        setattr(frame, f"margin_{side}", 0)
    for i, para in enumerate(paragraphs):
        p = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
        runs = para if isinstance(para, list) else [(para, bold_first and i == 0)]
        for text, bold in runs:
            run = p.add_run()
            run.text = text
            run.font.size = Pt(size)
            run.font.bold = bold
            run.font.color.rgb = color
            run.font.name = "Arial"
        p.space_after = Pt(10 if bullets else 4)
        if bullets:
            pPr = p._p.get_or_add_pPr()
            pPr.set("marL", "285750")
            pPr.set("indent", "-285750")
            bu = pPr.makeelement("{http://schemas.openxmlformats.org/drawingml/2006/main}buChar", {"char": "•"})
            pPr.append(bu)
    return box


TEMPLATE = {}


def set_title(slide, text: str) -> None:
    """Copy the title and slide-number shapes of the goal slide, then set the title text."""
    import copy
    for shape in list(slide.placeholders):
        shape._element.getparent().remove(shape._element)
    tree = slide.shapes._spTree
    for element in TEMPLATE["shapes"]:
        tree.append(copy.deepcopy(element))
    title = next(sh for sh in slide.shapes if sh.name == TEMPLATE["title_name"])
    runs = title.text_frame.paragraphs[0].runs
    runs[0].text = text
    for extra in runs[1:]:
        extra._r.getparent().remove(extra._r)


def footnote(slide, prs, text: str) -> None:
    text_box(slide, LEFT, Emu(int(prs.slide_height * 0.885)), Emu(prs.slide_width - 2 * LEFT), Emu(400000),
             [text], size=11, color=MUTED)


def style_chart(chart, title: str) -> None:
    chart.font.size, chart.font.name = Pt(12), "Arial"
    chart.has_title = True
    chart.chart_title.text_frame.text = title
    for run in chart.chart_title.text_frame.paragraphs[0].runs:
        run.font.size, run.font.bold = Pt(13), False
    for axis in (chart.category_axis, chart.value_axis):
        axis.tick_labels.font.color.rgb = MUTED
        axis.format.line.color.rgb = RGBColor(0xBF, 0xBF, 0xBF)
    chart.value_axis.major_gridlines.format.line.color.rgb = RGBColor(0xD9, 0xD9, 0xD9)


def axis_title(axis, text: str) -> None:
    axis.has_title = True
    axis.axis_title.text_frame.text = text
    for run in axis.axis_title.text_frame.paragraphs[0].runs:
        run.font.size, run.font.bold, run.font.color.rgb = Pt(12), False, MUTED


def replace_run_text(slide, old: str, new: str) -> None:
    for shape in slide.shapes:
        if shape.has_text_frame:
            for p in shape.text_frame.paragraphs:
                for run in p.runs:
                    if old in run.text:
                        run.text = run.text.replace(old, new)
                        return
    raise ValueError(f"text not found: {old}")


def add_paragraph_like(shape, template_index: int, text: str) -> None:
    """Append a paragraph that copies the formatting of an existing one."""
    import copy
    paragraphs = shape.text_frame.paragraphs
    new = copy.deepcopy(paragraphs[template_index]._p)
    paragraphs[-1]._p.addnext(new)
    runs = new.findall("{http://schemas.openxmlformats.org/drawingml/2006/main}r")
    for extra in runs[1:]:
        new.remove(extra)
    runs[0].find("{http://schemas.openxmlformats.org/drawingml/2006/main}t").text = text


def shape_with(slide, needle: str):
    for shape in slide.shapes:
        if shape.has_text_frame and needle in shape.text_frame.text:
            return shape
    raise ValueError(needle)


def ra_opt_slide(prs, layout):
    slide = prs.slides.add_slide(layout)
    set_title(slide, "Шинэ арга RA-Opt: хүлээх хугацааг томьёогоор олох")
    wstar = load(ROOT / "results" / "optimal" / "wstar.csv")
    comp = load(ROOT / "results" / "optimal" / "comparison.csv")
    regret = max(float(r["regret"]) for r in wstar)
    gains = [1 - float(r["j_ra_opt"]) / float(r["j_cpu_budget"]) for r in comp]
    gap = max(float(r["j_ra_opt"]) / float(r["j_best_fixed"]) - 1 for r in comp)
    clipper = [-100 * float(r["relative"]) for r in load(ROOT / "results" / "baselines" / "paired.csv")
               if r["ours"] == "ra_opt" and r["baseline"] == "clipper_j"]
    base_lo, base_hi = min(clipper), max(clipper)
    overall = {r["policy"]: float(r["mean_regret"]) for r in load(ROOT / "results" / "generalization" / "overall.csv")}
    gen_ours = 100 * overall.pop("ra_opt")
    gen_lo, gen_hi = 100 * min(overall.values()), 100 * max(overall.values())
    text_box(slide, LEFT, Emu(1250000), Emu(5600000), Emu(1300000), [
        [("Зардал: ", True), ("J = дундаж саатал + α × нэг өгөгдлийн CPU хугацаа", False)],
        [("Хамгийн бага J өгөх W:", True)],
        [("W* = (x* − 1) / λ,   x* = √[ (2λ(αh − c) − 1) / (1 + 2λc) ]", False)],
    ], size=16)
    text_box(slide, LEFT, Emu(2650000), Emu(5600000), Emu(3300000), [
        "Ирэх хурд λ, бэлтгэл h, боловсруулалт c-г ажиллах явцад үнэлж, W-г 0.1 с тутам томьёогоор тооцно",
        f"Томьёоны W* симуляцаар хайсан хамгийн сайн W-ээс {100 * regret:.2f}%-иас бага зөрсөн",
        f"RA-CPU-ээс {sum(g > 0 for g in gains)} нөхцөлд бүгдэд нь бага зардалтай ({100 * max(gains):.0f}% хүртэл)",
        f"Шинэ 16 нөхцөлд (өөр ачаалал, h, c) шилдэг тогтмол тохиргооноос дунджаар {gen_ours:.1f}% зөрнө "
        f"(бусад арга {gen_lo:.0f}–{gen_hi:.0f}%)",
        f"Clipper AIMD-ээс 4 нөхцөлд бүгдэд нь {base_lo:.1f}–{base_hi:.1f}%-иар бага зардалтай",
    ], size=16, bullets=True)
    # J(W) curve: formula vs simulation, lambda = 900/s, alpha = 20
    rows = [r for r in load(ROOT / "results" / "optimal" / "latency_model.csv") if r["rate"] == "900"]
    lam, alpha = 0.9, 20.0
    def cost(w):
        x = 1 + lam * w
        return (w + lam * w * w / 2) / x + H_MS + C_MS * (x + (x - 1) / x) + alpha * (C_MS + H_MS / x)
    data = XyChartData()
    line = data.add_series("Томьёо")
    for w in [1.5 + 0.5 * i for i in range(78)]:
        line.add_data_point(w, round(cost(w), 3))
    sim = data.add_series("Симуляц")
    for r in rows:
        sim.add_data_point(float(r["wait_ms"]),
                           round(float(r["simulated_latency"]) + alpha * float(r["simulated_cpu_per_event"]), 3))
    w_star = optimal_wait_ms(lam, H_MS, C_MS, alpha)
    star = data.add_series(f"W* = {w_star:.1f} мс")
    star.add_data_point(w_star, round(cost(w_star), 3))
    gframe = slide.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER_LINES_NO_MARKERS, Emu(6550000), Emu(1250000),
                                    Emu(5000000), Emu(4450000), data)
    chart = gframe.chart
    style_chart(chart, "Секундэд 900 өгөгдөл, α = 20")
    s_line, s_sim, s_star = chart.series
    s_line.format.line.color.rgb, s_line.format.line.width, s_line.smooth = GRAY, Pt(2.25), True
    for series, color, size in ((s_sim, INK, 7), (s_star, BLUE, 12)):
        series.format.line.fill.background()
        series.marker.style = XL_MARKER_STYLE.CIRCLE
        series.marker.size = size
        series.marker.format.fill.solid()
        series.marker.format.fill.fore_color.rgb = color
        series.marker.format.line.color.rgb = color
    chart.has_legend = True
    chart.legend.position, chart.legend.include_in_layout = XL_LEGEND_POSITION.BOTTOM, False
    chart.legend.font.size = Pt(12)
    chart.category_axis.minimum_scale, chart.category_axis.maximum_scale = 0, 40
    chart.value_axis.minimum_scale = 20
    axis_title(chart.category_axis, "Хүлээх хугацаа W (мс)")
    axis_title(chart.value_axis, "Зардал J (мс)")
    footnote(slide, prs, "α: 1 мс CPU хугацааг хэдэн мс сааталтай тэнцүүлэхийг заана. Симуляц: шугам нь томьёо, "
                         "цэг нь 10 давталтын дундаж. Харьцуулалт: 4 нөхцөл × 3 α, 30 давталт.")
    slide.notes_slide.notes_text_frame.text = (
        "[50 секунд]\nДараа нь би хүлээх хугацааг дүрмээр биш, томьёогоор олох аргыг судалсан. "
        "Саатал ба CPU хугацааг нэг зардал болгож, α жингээр нэгтгэв. Магадлалын загвараас энэ зардлыг "
        "хамгийн бага болгох W-ийн томьёо гарсан. Графикт саарал шугам нь томьёо, хар цэг нь симуляц: бараг яг таарч байна. "
        f"Томьёоны W симуляцаар хайсан хамгийн сайн утгаас {100 * regret:.2f} хувиас бага зөрсөн. "
        "Шинэ арга RA-Opt ирэх хурдыг ажиллах явцад үнэлж, W-г томьёогоор шууд тооцно. Симуляцид RA-CPU-ээс бүх "
        f"нөхцөлд бага зардалтай, урьдчилан тохируулсан шилдэг тогтмол тохиргооноос {100 * gap:.1f} хувиас ихгүй зөрсөн. "
        "Clipper системийн AIMD аргыг ижил нөхцөлд хэрэгжүүлж, параметрийг нь шударгаар сонгож харьцуулахад RA-Opt "
        f"бүх нөхцөлд {base_lo:.1f}-{base_hi:.1f} хувиар бага зардалтай байсан. Зохиохдоо ашиглаагүй шинэ ачаалал, "
        f"өөр зардлын параметртэй 16 нөхцөлд дахин тааруулалгүй туршихад RA-Opt шилдэг тогтмол тохиргооноос дунджаар "
        f"{gen_ours:.1f} хувь зөрсөн бол бусад аргууд {gen_lo:.0f}-{gen_hi:.0f} хувь зөрсөн.")
    return slide


def realtime_slide(prs, layout):
    slide = prs.slides.add_slide(layout)
    set_title(slide, "Бодит хэмжилт: хүлээх нь CPU хэмнэдэг үү?")
    overview = {r["policy"]: r for r in load(ROOT / "results" / "realtime_optimal" / "robust_overview.csv")
                if r["workload"] == "steady"}
    waits = ("2", "5", "10", "20")
    busy = [float(overview[f"fixed_W{w}"]["busy_ms_per_event"]) for w in waits]
    cpu = [float(overview[f"fixed_W{w}"]["cpu_ms_per_event"]) for w in waits]
    busy_drop, cpu_drop = 1 - busy[-1] / busy[0], 1 - cpu[-1] / cpu[0]
    runs = sum(len(load(p)) for p in (ROOT / "results" / "realtime_optimal").glob("**/raw_runs.csv"))
    stalls = load(ROOT / "results" / "realtime_optimal" / "robust_stalls.csv")
    stalled, considered = sum(int(s["stalled"]) for s in stalls), sum(int(s["runs"]) for s in stalls)
    cpu_rows = [r for r in load(ROOT / "results" / "realtime_cpu" / "comparison.csv") if r["resource"] == "cpu"]

    def j(row, name):
        return float(row[f"j_{name}"])
    alpha = lambda row: row["alpha"].removesuffix(".0")  # noqa: E731
    cpu_gap = max(j(r, f"ra_opt_cpu_a{alpha(r)}") / j(r, r["best_fixed"]) - 1 for r in cpu_rows
                  if r["workload"] in ("steady", "sinusoidal"))
    cpu_gain = [1 - j(r, f"ra_opt_cpu_a{alpha(r)}") / j(r, f"ra_opt_a{alpha(r)}") for r in cpu_rows
                if r["workload"] in ("steady", "sinusoidal", "step")]
    data = CategoryChartData()
    data.categories = [f"W = {w} мс" for w in waits]
    data.add_series("Завгүй хугацаа", [round(v, 2) for v in busy])
    data.add_series("Бодит CPU хугацаа", [round(v, 2) for v in cpu])
    gframe = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, LEFT, Emu(1250000), Emu(5600000),
                                    Emu(4450000), data)
    chart = gframe.chart
    style_chart(chart, "Нэг өгөгдөлд ногдох хугацаа (мс), жигд ачаалал")
    for series, color in zip(chart.series, (GRAY, BLUE)):
        series.format.fill.solid()
        series.format.fill.fore_color.rgb = color
    plot = chart.plots[0]
    plot.gap_width, plot.overlap = 60, -10
    plot.has_data_labels = True
    plot.data_labels.number_format, plot.data_labels.number_format_is_linked = "0.00", False
    plot.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
    plot.data_labels.font.size = Pt(12)
    chart.value_axis.minimum_scale, chart.value_axis.maximum_scale = 0, 1.0
    chart.has_legend = True
    chart.legend.position, chart.legend.include_in_layout = XL_LEGEND_POSITION.BOTTOM, False
    chart.legend.font.size = Pt(12)
    text_box(slide, Emu(6550000), Emu(1300000), Emu(5000000), Emu(4400000), [
        f"{runs} бодит хэмжилт: 7 арга × 4 нөхцөл × 20 давталт",
        f"W-г 2-оос 20 мс болгоход завгүй хугацаа {100 * busy_drop:.0f}%, бодит CPU ердөө {100 * cpu_drop:.0f}% буурсан",
        "Шалтгаан: багцын бэлтгэл хугацааны ихэнх нь дискийг хүлээх (fsync), энэ үед CPU ажилладаггүй",
        "Завгүй хугацаагаар үнэлбэл RA-Opt шилдэг аргуудаас 2–4%-д, аажмаар ихсэж буурах үед хамгийн сайн",
        "Засвар RA-Opt-CPU: багц бүрийн CPU-г хэмжиж h_cpu ≈ 0 гэж олоод W = 2 мс сонгосон",
        f"Бодит CPU-гээр RA-Opt-оос {100 * min(cpu_gain):.0f}–{100 * max(cpu_gain):.0f}% бага, шилдэг тогтмолоос "
        f"{100 * cpu_gap:.1f}%-иас ихгүй (жигд, синусоид)",
    ], size=16, bullets=True)
    footnote(slide, prs, f"20 давталтын медиан. Эхний давталтад компьютерын бусад процессоос болж {considered}-аас "
                         f"{stalled} хэмжилт гацсан (P95 > 250 мс) тул дундаж биш медиан ашигласан. Тогтмол тохиргооны багц 128.")
    slide.notes_slide.notes_text_frame.text = (
        f"[50 секунд]\nRA-Opt-ийг бодит компьютер дээр {runs} удаа хэмжсэн. Хамгийн сонирхолтой үр дүн энэ: "
        f"хүлээх хугацааг 2-оос 20 миллисекунд болгоход завгүй хугацаа {100 * busy_drop:.0f} хувь буурсан ч "
        f"процессын бодит CPU хугацаа ердөө {100 * cpu_drop:.0f} хувь буурсан. Учир нь багц бүрийн бэлтгэл хугацааны ихэнх нь "
        "дискэнд бичиж дуусахыг хүлээх хугацаа бөгөөд тэр үед процессор ажилладаггүй. Тиймээс загвар хүлээхийн ашгийг хэт өндөр "
        "үнэлсэн. Үүнийг засахын тулд багц бүрийн CPU хугацааг тусад нь хэмжиж, зөвхөн CPU-д ногдох бэлтгэлийн зардлыг "
        "тооцдог RA-Opt-CPU хувилбар хийсэн. Тэр энэ зардлыг тэг орчим гэж зөв олоод хамгийн бага хүлээлтийг сонгосон бөгөөд "
        f"бодит CPU-гээр тооцсон зардлаар RA-Opt-оос {100 * min(cpu_gain):.0f}-{100 * max(cpu_gain):.0f} хувиар бага байсан. "
        "Эхний давталтад компьютер гацсан хэмжилт олон байсан тул медиан ашигласан.")
    return slide


def main() -> None:
    prs = Presentation(SOURCE)
    slides = list(prs.slides)
    goal, demo, conclusion = slides[4], slides[9], slides[11]
    layout = goal.slide_layout
    title_shape = None
    for sh in goal.shapes:
        if sh.has_text_frame and sh.text_frame.text == "Зорилго":
            title_shape = sh
    number_shape = next(sh for sh in goal.shapes if sh.name.startswith("Slide Number"))
    TEMPLATE["shapes"] = [title_shape._element, number_shape._element]
    TEMPLATE["title_name"] = title_shape.name

    # --- text updates on kept slides
    replace_run_text(goal, "Алгоритм зохиож, Python хэлээр хэрэгжүүлэх",
                     "Алгоритм зохиож, оновчтой хүлээх хугацааны томьёо гаргаж, Python хэлээр хэрэгжүүлэх")
    bullets = shape_with(demo, "python3 demo.py steady")
    add_paragraph_like(bullets, 0, "Бичлэг (программ ажиллахгүй бол): presentation/demo_video.mp4, 1 мин 55 с")
    demo.notes_slide.notes_text_frame.text += "\nКомпьютер ажиллахгүй бол demo_video.mp4 бичлэгийг үзүүлнэ (1 мин 55 с)."

    numbered = shape_with(conclusion, "58.9%")
    add_paragraph_like(numbered, 0, "Оновчтой хүлээх хугацааг томьёогоор олж болно (алдагдал 0.07%-иас бага). "
                                    "Гэхдээ бодит системд багцын зардлын ихэнх нь диск хүлээх тул CPU хэмнэлт бага (6%).")
    future = shape_with(conclusion, "Das нар")
    heading = shape_with(conclusion, "Цаашдын ажил")
    for shape in {id(future): future, id(heading): heading}.values():
        shape.top = shape.top + Emu(560000)
    replace_run_text(conclusion, "Apache Flink зэрэг өгөгдөл боловсруулах бодит системд турших",
                     "Багцын зардлыг CPU ба диск хүлээлтэд салгаж загварчлах, Apache Flink дээр турших")
    replace_run_text(conclusion, "Нийтлэгдсэн аргуудыг (Das нар, Clipper) ижил нөхцөлд хэрэгжүүлж харьцуулах",
                     "DyBBS болон Das, Clipper-ийн бүрэн хувилбартай бодит системд харьцуулах")
    del future
    conclusion.notes_slide.notes_text_frame.text = (
        "[40 секунд]\nДөрвөн зүйлээр дүгнэе. Нэгдүгээрт, өгөгдөл гэнэт олшроход санал болгосон арга энгийн суурь аргаас "
        "58.9 хувиар бага сааталтай, харин сайн тогтмол тохиргоотой бараг ижил. Хоёрдугаарт, олон өгөгдөл хүлээж байхад "
        "багцыг жижигрүүлж болохгүй. Гуравдугаарт, санал болгосон арга үргэлж илүү биш, ачааллыг урьдчилан мэдэхгүй үед "
        "хэрэгтэй. Дөрөвдүгээрт, оновчтой хүлээх хугацааг томьёогоор олж болох ч бодит системд багцын зардлын ихэнх нь "
        "диск хүлээх хугацаа байсан. Анхаарал тавьсанд баярлалаа.")

    # --- new slides (appended), then reorder
    new_opt = ra_opt_slide(prs, layout)
    new_real = realtime_slide(prs, layout)

    sld_ids = prs.slides._sldIdLst
    entries = list(sld_ids)
    old = entries[:12]
    opt_entry, real_entry = entries[12], entries[13]
    # old indices: 0 title, 1 methods (drop), 2 seq-vs-batch, 3 problem, 4 goal, 5 method, 6 sim results,
    # 7 when better, 8 real check, 9 demo, 10 summary (drop), 11 conclusion
    order = [old[0], old[2], old[3], old[4], old[5], old[6], old[7], opt_entry, old[8], real_entry, old[9], old[11]]
    for drop in (old[1], old[10]):
        prs.part.drop_rel(drop.rId)
    for entry in entries:
        sld_ids.remove(entry)
    for entry in order:
        sld_ids.append(entry)
    del new_opt, new_real
    prs.save(TARGET)
    print(f"wrote {TARGET} with {len(prs.slides)} slides")


if __name__ == "__main__":
    main()
