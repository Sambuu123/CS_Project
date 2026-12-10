# Week 10 явцын тайлан

**Төслийн нэр:** Resource-Aware Adaptive Batching for Real-Time Data Stream Processing  
**Монгол нэр:** Нөөцийн хэрэглээг харгалзан бодит цагийн өгөгдлийн урсгал боловсруулах batch хэмжээг дасан зохицуулан оновчлох нь.

## Судалгааны үндэслэл ба асуудал

Тогтмол batch size нь хувьсамтгай event rate-д latency, throughput, memory-ийн тэнцвэрийг хангахгүй байж болно. Динамик тохируулгын нөлөөг CPU буурна гэх мэт чиглэлийн таамгаар бус, ижил workload дахь хэмжилтээр шалгах шаардлагатай. Баталгаажсан академик эх сурвалж хараахан нэмээгүй; literature review болон ишлэлийг эх сурвалжаар нягтлах шаардлагатай.

## Зорилго

Fixed, queue-based adaptive, resource-aware adaptive batching-ийг ижил event schedule болон боловсруулах функцээр харьцуулж throughput, latency, CPU, memory болон queue behavior хэмжих.

## Одоо хэрэглэгддэг хандлага ба судалгааны gap

Туршилтын харьцуулалтын суурь болгон fixed batching, queue telemetry-д суурилсан threshold controller, resource-aware heuristic-ийг хэрэгжүүлэв. Эдгээр аргуудын академик суурь болон судалгааны gap-ийг баталгаажсан өгүүллээр дэмжээгүй хэвээр; энд шинэ/анхдагч арга гэж мэдэгдээгүй.

## Хэрэгжүүлсэн алгоритм ба арга зүй

- **Fixed:** batch size 1, 10, 50, 100, 500; эхний event-ээс хойш 20 ms default maximum wait (тохируулгатай).
- **Queue adaptive:** queue length болон өсөлтийн хурдыг ажиглаж, min/max хэмжээнд batch-ийг өөрчилнө. Өсгөх/бууруулах тусдаа queue band, cooldown болон өөрчлөлтийн log-той.
- **Resource-aware:** CPU, process RSS, queue length/growth, recent latency, target latency-г авч EMA smoothing хэрэглэнэ. Latency зорилт хэтэрсэн эсвэл memory limit хүрсэн үед бууруулна; queue өсөж, latency/resource headroom байгаа үед нэмнэ. CPU өндөр байх нь дангаараа багцыг бууруулах шалтгаан биш.

Ижил seeded nonhomogeneous Poisson arrival schedule, bounded queue, нэг ижил processor function хэрэглэнэ. Latency нь амжилттай queue admission-ээс processing completion хүртэл monotonic clock-оор хэмжигдэнэ. Dropped нь queue-д ороогүй, unfinished нь дуусахад үлдсэн event. Actual arrival rate-ийг тохируулсан target-аас бус, admission болсон event count / configured generation duration-аар тооцов. Throughput-ийн run хугацаанд producer ба drain үе орсон.

## Туршилтын framework ба өгөгдөл

Stage 5 runner нь Low (100/s), Medium (1,000/s), High (5,000/s), Burst (1,000→10,000/s), Variable (500–8,000/s) workload, configurable duration, seed, warm-up, repetitions, machine/configuration metadata, queue drain болон event accounting дэмжинэ. Бүрэн туршилтын default нь configuration бүрт гурван давталт. Raw result, timeseries, controller decision тус тусдаа CSV-д бичигдэнэ.

**Pilot тохиргоо:** Low target 100 event/s; duration 0.75 s; seed 1000; warm-up 20 event; max batch wait 20 ms; latency target 100 ms; configuration бүр n=1. Machine: Linux 7.0.0-38-generic x86\_64, Python 3.14.4, 8 logical / 4 physical CPU, system RAM 15,219.34 MB. CPU загварын нэр орчноос буцаагдаагүй.

## Бодит pilot хэмжилт

Тохиргоо бүр ижил seed-тэй 66 event үүсгэсэн. 66 нь queue-д амжилттай орж, 66 боловсруулагдсан; dropped=0, unfinished=0. Generated болон admitted rate 88 event/s байв. Хүссэн 100/s-тэй тэнцүү гэж үзээгүй.

| Тохиргоо | Throughput (event/s) | Дундаж latency (ms) | P50 (ms) | P95 (ms) | P99 (ms) | Process CPU (%) | Process RSS mean (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Fixed-1 | 84.30 | 0.125 | 0.126 | 0.163 | 0.171 | 2.59 | 24.91 |
| Fixed-10 | 84.25 | 15.040 | 17.899 | 21.666 | 22.136 | 5.18 | 25.04 |
| Fixed-50 | 84.31 | 14.887 | 17.974 | 21.917 | 22.015 | 1.29 | 25.09 |
| Fixed-100 | 84.40 | 15.003 | 17.707 | 21.624 | 21.910 | 2.59 | 25.14 |
| Fixed-500 | 84.43 | 15.152 | 18.172 | 21.474 | 22.026 | 3.90 | 25.21 |
| Queue adaptive | 84.35 | 14.591 | 17.311 | 21.254 | 22.181 | 3.89 | 25.29 |
| Resource-aware | 84.46 | 15.027 | 18.407 | 21.503 | 21.785 | 5.18 | 25.36 |

Run total duration drain оролцуулан ойролцоогоор 0.781–0.783 s байв. Process RSS peak 24.93–25.36 MB; system-wide CPU mean 3.05–13.22%; system memory utilization 41.10–42.10% хэмжигдсэн. Queue peak 0–1 event байв. Process болон system resource хэмжүүрүүдийг тусад нь хадгалсан.

## Урьдчилсан шинжилгээ

Энэ pilot-д throughput 84.19–84.46 event/s-ийн нарийн хүрээнд байсан. Fixed-1-ийн latency 0.125 ms mean, бусад зургаан тохиргоо 14.59–15.15 ms mean ажиглагдсан; энэ туршилтын 20 ms maximum batch wait нь бага arrival rate дээр багц бүрдэхийг хүлээх нөлөөтэй нийцэж байна. Гэхдээ n=1, нэг seed, 0.75 s тул энэ нь баталгаажсан шалтгаант дүгнэлт биш. Process CPU болон RSS-д тогтвортой алгоритмын чиг хандлага тогтоох өгөгдөл хүрэлцэхгүй. CPU-г багасгасан гэсэн дүгнэлт хийхгүй.

Давталт бүр ганц учир mean нь тухайн ганц хэмжилттэй тэнцэнэ, стандарт хазайлт тооцогдохгүй. Графикт error bar байхгүй. Fixed-1-ийн latency бага гарсан нь зөвхөн энэ богино, бага rate pilot-ийн ажиглалт бөгөөд алгоритмын ерөнхий давууг тогтоохгүй. Олон давталт болон бусад workload шаардлагатай.

## Pilot графикууд

![Throughput comparison](../results/pilot/graphs/throughput_events_sec_low.png)

![Average latency comparison](../results/pilot/graphs/average_latency_ms_low.png)

![P95 latency comparison](../results/pilot/graphs/p95_latency_ms_low.png)

![Process CPU comparison](../results/pilot/graphs/mean_cpu_pct_low.png)

![Process memory comparison](../results/pilot/graphs/mean_process_memory_mb_low.png)

![Queue length over time](../results/pilot/graphs/queue_length_low.png)

![Batch size over time](../results/pilot/graphs/batch_size_low.png)

## Файлууд

- Түүхий хэмжилт: [`raw_results.csv`](../results/pilot/raw_results.csv)
- Timeline: [`timeseries.csv`](../results/pilot/timeseries.csv)
- Controller log: [`controller_decisions.csv`](../results/pilot/controller_decisions.csv)
- Mean/std summary: [`analysis_summary.csv`](../results/pilot/analysis_summary.csv)
- System болон тохиргооны metadata: [`run_metadata.json`](../results/pilot/run_metadata.json)

## Хязгаарлалт ба дараагийн алхам

Пилот зөвхөн Low workload дээр, configuration бүр нэг 0.75 секундийн давталттай. Богино sample нь tail latency болон resource average-ийн тогтвортой үнэлгээнд хангалтгүй. Нэг ижил seed-ийг алгоритм бүрт fair comparison-д зориуд хэрэглэсэн тул энэ пилот random seed-ийн хэлбэлзлийг хэмжихгүй. Дараагийн алхам: бүх 5 workload, 3+ seed давталттай бүрэн туршилт; raw data-ийн integrity шалгалт; mean/std болон time-series хэлбэлзэл; controller threshold sensitivity; баталгаажсан ном зүйн тойм. Ямар ч урт туршилтыг автоматаар эхлүүлээгүй.
