# Resource-Aware Adaptive Batching

Бодит цагийн өгөгдлийн урсгалын багцын хэмжээ `B` ба хүлээлгийн босго `W`-ийг нөөцийн төлөвөөр тохируулах судалгаа. Тогтмол, сааталд суурилсан, RA, RA-CPU аргуудыг дискрет үйл явдлын симулятор болон бодит дискний бичилттэй прототипоор харьцуулна. Тайлан: `thesis/main.pdf`.

## Гол үр дүн

- Огцом ачаалалд RA-CPU-ийн P95 сааталд суурилсан энгийн суурь аргаас 58.9%-иар бага (симуляц, 30 seed). Уг суурь арга сул бөгөөд нийтлэгдсэн аргуудыг төлөөлөхгүй. Тогтмол 128/20-той харьцуулахад ялгаа 0.3%. 250 мс-ийн зорилтыг аль ч арга хангаагүй.
- Тогтвортой ачаалалд P95 31.9-өөс 14.1 мс болсон, боловсруулагчийн завгүй хувь 16.9 нэгжээр өссөн. Бодит хэмжилтэд завгүй хувь 21.5, процессийн CPU хугацаа 2.1 нэгжээр өссөн.
- Сайн сонгосон тогтмол тохиргоо (`B=128, W=10 мс`) бусад гурван ачаалалд RA-CPU-ээс бага P95, бага завгүй хувьтай.
- Өргөтгөл (RA-Opt): саатал + α·CPU зардлыг багасгах `W*`-ийн хаалттай томьёо симуляцаар хайсан утгаас 0.07%-иас бага зөрнө. RA-Opt нь RA-CPU-ээс бүх ачаалалд бага зардалтай, ачааллыг мэддэг шилдэг тогтмол `W`-ээс 1.2%-иас ихгүй зөрнө.
- RA-Opt-ийн бодит хэмжилт (560): `W`-г 2→20 мс болгоход завгүй хугацаа 36%, процессийн бодит CPU ердөө 6% буурсан. Багцын зардал голчлон fsync-ийн I/O хүлээлт тул бодит CPU-ийн хувьд хамгийн бага `W` оновчтой.
- Нийтлэгдсэн аргын санаа (Clipper AIMD, Das нарын тогтвортой цэг, параметрийг DEV seed дээр сонгосон): RA-Opt саатал + CPU зардлаар Clipper-ээс бүх ачаалалд 3.9–7.3%, Das-аас 3 ачаалалд бага. Зөвхөн P95-аар Clipper, Das тогтвортой/синусоид ачаалалд RA-CPU-ээс сайн.
- Ерөнхийлөлт (зохиохдоо ашиглаагүй 4 ачаалал × 4 зардлын тохиргоо, дахин тааруулаагүй): RA-Opt хойноос сонгосон шилдэг тогтмол W-ээс дунджаар 0.5%, хамгийн ихдээ 6.2% зөрсөн; бусад арга дунджаар 9–83%.
- Баталгаажуулах туршилт (урьдчилан бүртгэсэн шалгуур, шинэ seed 201–230): багцын дээд хэмжээг 128-аас эхлүүлэхэд RA-Opt-ийн J дунджаар 0.56%, хамгийн ихдээ 5.4% буурсан, муудсан нөхцөлгүй — хүлээн авсан.
- RA-Opt-CPU (зөвхөн CPU-д ногдох багцын зардлыг тооцдог): бодит хэмжилтэд h_cpu ≈ 0 гэж зөв үнэлж W = 2 мс сонгосон; бодит CPU-гээр тооцсон зардлаар RA-Opt-оос 8–28% бага, жигд/синусоид ачаалалд шилдэг тогтмолоос ≤ 1.2% зөрүүтэй (320 хэмжилт).
- Бодит хэмжилттэй харьцуулахад симуляцийн P95-ын алдааны медиан тогтвортой, синусоид ачаалалд 1.2%, огцом ачаалалд 39.3%.

## Хавтаснууд

- `src/streambatch/` — ачаалал, удирдлага (`controllers.py`), симулятор, бодит цагийн прототип (`realtime.py`).
- `experiments/` — туршилтын скриптүүд; нийтлэг тохиргоо `common.py`-д.
- `results/` — түүхий өгөгдөл, нэгтгэл; `extended/`, `realtime/` дэд хавтастай.
- `tests/` — 130 нэгж тест (онолын загвартай харьцуулалт, үр дүнгийн давтагдах чанар орсон), кодын хамралт 99%.
- `thesis/` — тайлангийн LaTeX эх, зураг, PDF.
- `docs/` — гарын авлага, хамгаалалтын асуулт, өөрчлөлтийн түүх.
- `presentation/` — 5 минутын слайд, слайдын тайлбар, demo үзүүлэх заавар.
- `archive/` — өмнөх хувилбар, эх материал.

## Ажиллуулах

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m coverage run --source=src/streambatch -m unittest discover -s tests && python3 -m coverage report -m
PYTHONPATH=src python3 experiments/run_experiments.py   # 840 симуляц, ~10 секунд
PYTHONPATH=src python3 experiments/run_extended.py      # өргөтгөсөн туршилт, ~2 минут
PYTHONPATH=src python3 experiments/trace_controller.py  # шийдвэрийн график
PYTHONPATH=src python3 experiments/run_optimal.py       # RA-Opt (W* томьёо) туршилт, ~1 минут
PYTHONPATH=src python3 experiments/run_confirm_batchcap.py # урьдчилан бүртгэсэн баталгаажуулах туршилт, ~2 минут
PYTHONPATH=src python3 experiments/run_realtime_cpu.py    # RA-Opt-CPU бодит хэмжилт, ~90 минут
PYTHONPATH=src python3 experiments/run_generalization.py  # шинэ ачаалал, зардлын 16 нөхцөл, ~4 минут
PYTHONPATH=src python3 experiments/run_baselines.py     # Clipper AIMD, Das нарын аргатай харьцуулалт, ~1 минут
PYTHONPATH=src python3 experiments/run_realtime_optimal.py  # RA-Opt бодит хэмжилт, ~75 минут (--seed-offset 10 --out results/realtime_optimal/rep2)
PYTHONPATH=src python3 experiments/analyze_realtime_optimal.py  # хоёр давталтыг медианаар шинжлэх
PYTHONPATH=src python3 presentation/make_demo_video.py  # 2 минутын demo видео → presentation/demo_video.mp4
PYTHONPATH=src python3 experiments/run_realtime.py      # бодит хэмжилт, ~35 минут, зөвхөн Linux
python3 demo.py bursty
```

`run_realtime.py` өмнөх бодит хэмжилтийг дарж бичнэ. Зөвхөн хүснэгт, графикийг дахин гаргах бол `--report-only` нэмнэ. График зурахад `matplotlib` хэрэгтэй.

Тайлан хөрвүүлэх: `cd thesis && latexmk -xelatex -interaction=nonstopmode main.tex`. Дэлгэрэнгүйг [гарын авлагаас](docs/README_MN.md) үзнэ үү.
