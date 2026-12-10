# Week 10 Research Progress Summary

## Project title

**Resource-Aware Adaptive Batching for Real-Time Data Stream Processing**  
**Монгол:** Нөөцийн хэрэглээг харгалзан бодит цагийн өгөгдлийн урсгал боловсруулах batch хэмжээг дасан зохицуулан оновчлох нь.

## Судалгааны асуудал

Өөрчлөгдөх event arrival rate-д нэг тогтмол batch size хэрэглэх нь latency, throughput болон queue behavior-ийн тэнцвэрт нөлөөлж болно. Queue болон нөөцийн хэмжилтээр batch size-ийг тохируулах нь энэ тэнцвэрийг сайжруулах эсэхийг ижил workload дээр туршилтаар шалгана.

## Судалгааны зорилго

Fixed batching, queue-based adaptive batching, resource-aware adaptive batching-ийг ижил event schedule болон processor workload дээр харьцуулж, throughput, latency, CPU, memory, queue length, batch size-ийг хэмжих.

## Онолын судалгаа

Week 10 тоймд урсгал боловсруулалтын үндсэн ойлголт, time/window semantics болон benchmarking-ийн хэмжүүр, workload-ийг тодорхойлох шаардлагыг авч үзэв. Ашигласан peer-reviewed өгүүллүүд нь Fragkoulis нарын урсгал системийн тойм, Affetti нарын execution semantics-ийн судалгаа юм. Эдгээр нь тухайн controller-ийг баталгаажуулахгүй; resource-aware heuristic-ийг энэ төслөөр хэрэгжүүлсэн туршилтын хувилбар гэж тодорхойлно. Судалгааны шинэлэг байдлын баталгаа гаргаагүй.

## Хэрэгжүүлсэн алгоритмууд

- **Fixed batching:** batch size 1, 10, 50, 100, 500; эхний event-ээс хойш 20 ms maximum wait.
- **Queue-based adaptive:** queue length/growth, ялгаатай өсгөх/бууруулах босго, min/max хязгаар, cooldown.
- **Resource-aware adaptive:** EMA smoothing-тэй CPU, процессын RSS, queue, recent latency болон latency target ашиглана; CPU өндөр гэдгээр дангаар нь batch бууруулахгүй.

## Системийн архитектур

Seed-тэй synthetic event scheduler → bounded asynchronous queue → batching controller/collector → shared batch processor. Resource monitor нь process болон system CPU/memory-г тусад нь түүвэрлэнэ. Metrics collector нь latency, throughput, queue болон batch хэмжээг бүртгэж, runner CSV/JSON, analyzer summary болон график үүсгэнэ.

## Туршилтын арга зүй

Low (100/s), Medium (1,000/s), High (5,000/s) workload; нэг run 10 секунд; тохиргоо бүр 3 давталт; 5 fixed хэмжээ ба 2 adaptive алгоритм; нийт 63 run. Ижил scenario болон repeat-д нэг seed-ийг бүх алгоритмд хэрэглэнэ. Runner sequential. Хүссэн total timed runtime нь 630 секунд буюу 10.5 минут, дээр нь warm-up, drain, CSV бичилт болон analysis нэмэгдэнэ. Suite-ийн seed эхлэл: 202610; repeat seed-үүд 202610–202612. Хэмжүүрүүд нь бодит хэмжсэн event/resource утга.

## Бодит хэмжилт

### Өмнөх pilot

`results/pilot/analysis_summary.csv` дахь Low pilot нь 0.75 секунд, n=1, target 100 event/s, seed 1000 байсан. Алгоритм бүрт 66 event generated/admitted/completed, dropped=0, unfinished=0. Admission rate 88 event/s; хэмжсэн throughput ойролцоогоор 84.25–84.46 event/s. Fixed-1-ийн mean latency 0.125 ms; бусад тохиргоо ойролцоогоор 14.59–15.15 ms. Энэ богино пилот нь нийтлэг дүгнэлт хийхэд хангалтгүй.

Pilot-ийн timeseries-д Fixed-1 нь 66 batch-ийн бүгдэд size 1 байсан. Fixed-10/50/100/500 тус бүр болон хоёр adaptive controller тус бүр 22 batch гаргасан; бүгдийн бодит хэмжээ 1–8, дундаж 3 байсан. Queue controller-ийн хүссэн хэмжээ 10-аас 4 хүртэл буурсан ч observed batch size distribution нь бусад том fixed size болон resource-aware хувилбартай ижил байв. Бага rate, 20 ms timeout нь configured target size-аас өмнө batch flush хийхэд хүргэсэн. Иймээс pilot-д controller decision өөрчлөгдсөн ч бодит batch size-ийн тархалт өөрчлөгдсөн гэж хэлэх нотолгоо байгаагүй.

### Week 10 suite

63/63 run бүрэн дууссан (scenario тус бүрт 21; тохиргоо тус бүр n=3). Нийт 10 секундийн timed workload-д гаднах warm-up/drain болон бичилтийн хугацаа нэмэгдсэн.

| Scenario | Target rate | Mean admitted rate (range, events/s) | Total admitted | Dropped / unfinished |
|---|---:|---:|---:|---:|
| Low | 100/s | 101.33 (98.7–104.1) | 21,280 | 0 / 0 |
| Medium | 1,000/s | 1,012.53 (999.9–1,024.6) | 212,632 | 0 / 0 |
| High | 5,000/s | 5,016.13 (4,997.5–5,043.1) | 1,053,388 | 0 / 0 |

Хүссэн arrival rate-ийг generator гурван сценари дээр ойролцоогоор хангажээ; бодит admitted rate-ийг target-тэй адил гэж орлуулаагүй. Нийт 63 run-д drop, unfinished байхгүй. Дундаж run elapsed Low 10.024 s, Medium 10.051 s, High 10.052 s.

Run host нь Linux x86_64, 8 logical / 4 physical CPU, 15,219.35 MB system RAM. Өгөгдлийн бүх run-д бүртгэсэн process RSS peak-ийн хамгийн их нь 238.49 MB; peak queue length бүх хэмжилтэд 1 event байв. Үүнтэй харьцуулахад эхний conservative runtime estimate нь 630 секундээс эхэлж warm-up, drain, analysis-ийг нэмэхээр тооцсон.

Хүснэгтэд `mean ± sample SD` харуулсан. Throughput бүх аргын хувьд нэг workload дотор бараг адил байсан; Low 101.1, Medium 1,007.4, High ойролцоогоор 4,990 events/s. Adaptive-ийн throughput давуу тал хэмжилтээр харагдсангүй.

| Scenario | Тохиргоо | Throughput (events/s) | Дундаж latency (ms) | P95 (ms) | Process CPU (%) | Process RSS (MB) |
|---|---|---:|---:|---:|---:|---:|
| Low | Fixed-10 | 101.1 ± 2.57 | 14.32 ± 0.19 | 21.42 ± 0.05 | 4.70 | 29.15 |
| Low | Queue adaptive | 101.1 ± 2.58 | 1.58 ± 0.02 | 14.91 ± 1.11 | 4.37 | 30.48 |
| Low | Resource-aware | 101.1 ± 2.58 | 14.29 ± 0.14 | 21.49 ± 0.01 | 4.71 | 31.08 |
| Medium | Fixed-10 | 1,007.4 ± 12.36 | 4.69 ± 0.10 | 11.31 ± 0.31 | 13.26 | 53.86 |
| Medium | Queue adaptive | 1,007.4 ± 12.33 | 0.39 ± 0.01 | 2.42 ± 0.10 | 14.33 | 56.19 |
| Medium | Resource-aware | 1,007.4 ± 12.35 | 4.66 ± 0.05 | 11.24 ± 0.35 | 12.16 | 60.18 |
| High | Fixed-10 | 4,990.6 ± 23.72 | 1.08 ± 0.03 | 2.65 ± 0.09 | 30.56 | 158.96 |
| High | Queue adaptive | 4,990.5 ± 23.73 | 0.14 ± 0.01 | 0.32 ± 0.02 | 37.08 | 166.14 |
| High | Resource-aware | 4,990.5 ± 23.59 | 1.10 ± 0.02 | 2.73 ± 0.05 | 34.09 | 184.66 |

CPU ба RSS-ийн дээрх утгууд нь mean; эдгээр хэмжүүрийн sample SD мөн бүх давталтын raw утга `analysis_summary.csv`-д байна. System-wide CPU болон system memory-ийн mean/std тусдаа summary талбарууд болон графикуудаар хадгалагдсан.

Queue adaptive-ийг Fixed-10-тай харьцуулахад average latency Low/Medium/High-д тус тус 89.0%, 91.6%, 87.0%-иар бага; P95 нь 30.4%, 78.6%, 87.9%-иар бага байв. Гэвч хамгийн бага latency-тай Fixed-1-тэй харьцуулахад queue adaptive-ийн latency бүх workload-д өндөр байлаа: Fixed-1 average нь 0.12, 0.08, 0.07 ms; Queue adaptive 1.58, 0.39, 0.14 ms. Иймээс дүгнэлт нь baseline-аас хамаарна. Resource-aware хувилбар Fixed-10-той ойролцоо latency үзүүлсэн: average latency-ийн өөрчлөлт -0.2%, -0.6%, +2.3%, P95-ийн өөрчлөлт +0.3%, -0.6%, +3.0% байв.

Queue controller-ийн гурван давталт бүрт size 10→8→6→4→3→2→1 гэж зургаан удаа бууруулсан (scenario бүр 18 change log). Бодитоор боловсруулсан batch-ийн дундаж хэмжээ Queue-д Low/Medium/High тус тус 1.09/1.12/1.12 байв. Resource-aware controller 1,758 telemetry decision бүртгэлтэй боловч size өөрчлөлт 0: latency 100 ms target, memory 512 MB limit, queue өндөр босгыг эдгээр workload-д давсангүй. Тиймээс resource-aware арга энэ suite-д дасан зохицох шийдвэр гаргаагүй. Түүний observed batch mean Low-д timeout-ийн улмаас 3.03, Medium/High-д ойролцоогоор 10 байв.

CPU ба memory-ийн үр дүн trade-off-той. Queue adaptive process CPU Fixed-10-оос Medium-д 8.1%, High-д 21.3%-иар өндөр; RSS 4.3–4.6%-иар өндөр байв. Resource-aware CPU Medium-д 8.3%-иар бага боловч Low-д бараг адил, High-д 11.5%-иар өндөр; RSS бүх workload-д Fixed-10-оос 6.6–16.2%-иар өндөр байв. System-wide CPU ба memory utilization нь тусдаа CSV/графикт бий; тэдгээрийг process-level үр дүнтэй хольж тайлбарлаагүй.

## Өгөгдлийн шинжилгээ

Analyzer нь throughput, average/P95 latency, process болон system CPU, process RSS, system memory-ийн mean ба давталтын sample standard deviation гаргана. Queue length болон observed batch size-г time series-ээр дүрслэнэ. Summary CSV-д adaptive хувилбарын percentage difference-ийг Fixed-10 болон тухайн metric-ийн хамгийн сайн fixed baseline-тай харьцуулан тооцож, baseline-ийг тэмдэглэсэн. Хамгийн сайн fixed baseline-д throughput-ийн микроскоп зөрүү гарсан тул throughput-ийн бүх алгоритмыг практик утгаараа ижил гэж тайлбарлав.

## Урьдчилсан дүгнэлт

Week 10-ийн хэмжилтэд throughput гурван алгоритмын хооронд ижил түвшинд байв. Queue controller нь batch size-ийг 1 хүртэл бууруулж, Fixed-10-тай харьцуулахад latency/P95-ийг мэдэгдэхүйц бууруулсан боловч Fixed-1-ийг latency-аар даваагүй бөгөөд CPU, RSS-ийн өртөг өссөн. Resource-aware controller-ийн threshold энэ туршилтад идэвхжээгүй тул түүний үр дүн үндсэндээ batch size 10, timeout-той fixed baseline-тэй адил. Иймд одоогийн өгөгдөл adaptive batching бүх нөхцөлд илүү гэж батлахгүй; сонгосон baseline болон metric-ээс хамаарсан trade-off харуулж байна.

## Хязгаарлалт

- Синтетик нэг процессын prototype нь production distributed stream processor биш.
- Queue болон process CPU/RSS нь 50 ms орчим polling интервалаар sampled; богино оргил утгыг алдаж болно.
- CPU percentage нь процессын interval sample-ийн mean; wall-clock бүртгэсэн үргэлжилсэн CPU хэмжилт биш.
- Generator нь timer/event-loop scheduling хязгаартай; target rate-ийг баталгаатай хүрсэн гэж үзэхгүй, actual event count-ийг тайлагнана.
- 3 repetition нь урьдчилсан харьцуулалтанд зориулагдсан; бусад төхөөрөмж, бодит workload болон seed-үүдэд ерөнхийлөхгүй.
- Графикт хэмжсэн summary/time-series л ашиглана.

## Цаашдын ажил

Generator-ийн achieved rate ба scheduling jitter-ийг шалгах; олон seed, урт run болон бодит trace нэмэх; controller-ийн threshold sensitivity турших; CPU sampling-ийн interval/нарийвчлалыг үнэлэх; batching/resource control-ийн холбогдох ажлыг өргөтгөх; өгөгдөл болон кодын давтагдах байдлыг хадгалах.

## Файлын замууд

- Pilot raw/summary/timeseries/decision/metadata: [`results/pilot/`](../results/pilot/)
- Week 10 raw: [`raw_results.csv`](../results/week10/raw_results.csv)
- Week 10 timeline: [`timeseries.csv`](../results/week10/timeseries.csv)
- Week 10 controller log: [`controller_decisions.csv`](../results/week10/controller_decisions.csv)
- Week 10 seeds/configuration/machine metadata: [`run_metadata.json`](../results/week10/run_metadata.json)
- Week 10 mean, SD болон relative differences: [`analysis_summary.csv`](../results/week10/analysis_summary.csv)

### Шинэ графикууд

**Low:** [throughput](../results/week10/graphs/throughput_events_sec_low.png), [average latency](../results/week10/graphs/average_latency_ms_low.png), [P95 latency](../results/week10/graphs/p95_latency_ms_low.png), [process CPU](../results/week10/graphs/mean_cpu_pct_low.png), [process RSS](../results/week10/graphs/mean_process_memory_mb_low.png), [system CPU](../results/week10/graphs/mean_system_cpu_pct_low.png), [system memory](../results/week10/graphs/mean_system_memory_pct_low.png), [queue length](../results/week10/graphs/queue_length_low.png), [observed batch size](../results/week10/graphs/batch_size_low.png).

**Medium:** [throughput](../results/week10/graphs/throughput_events_sec_medium.png), [average latency](../results/week10/graphs/average_latency_ms_medium.png), [P95 latency](../results/week10/graphs/p95_latency_ms_medium.png), [process CPU](../results/week10/graphs/mean_cpu_pct_medium.png), [process RSS](../results/week10/graphs/mean_process_memory_mb_medium.png), [system CPU](../results/week10/graphs/mean_system_cpu_pct_medium.png), [system memory](../results/week10/graphs/mean_system_memory_pct_medium.png), [queue length](../results/week10/graphs/queue_length_medium.png), [observed batch size](../results/week10/graphs/batch_size_medium.png).

**High:** [throughput](../results/week10/graphs/throughput_events_sec_high.png), [average latency](../results/week10/graphs/average_latency_ms_high.png), [P95 latency](../results/week10/graphs/p95_latency_ms_high.png), [process CPU](../results/week10/graphs/mean_cpu_pct_high.png), [process RSS](../results/week10/graphs/mean_process_memory_mb_high.png), [system CPU](../results/week10/graphs/mean_system_cpu_pct_high.png), [system memory](../results/week10/graphs/mean_system_memory_pct_high.png), [queue length](../results/week10/graphs/queue_length_high.png), [observed batch size](../results/week10/graphs/batch_size_high.png).

- Thesis bibliography: Fragkoulis et al. (2024), DOI `10.1007/s00778-023-00819-8`; Affetti et al. (2017), DOI `10.1186/s40537-017-0072-9`.
- MUST Thesis PDF: `../Resource_Aware_Batching_Thesis/main.pdf` (LaTeX compile бүрэн баталгаажсаны дараа)
