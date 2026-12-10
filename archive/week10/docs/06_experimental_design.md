# Туршилтын загвар

Төлөвлөсөн workload: Low 100/s, Medium 1,000/s, High 5,000/s, Burst 1,000→10,000/s, Variable 500–8,000/s. Эдгээр нь target rate; бодит achieved/admitted rate-ийг заавал тайлагнана. Duration тохируулгатай, configuration бүр дор хаяж гурван давталттай, seed-үүд урьдчилан тогтоосон байна.

Үзүүлэлт: throughput, mean/P50/P95/P99 latency, process CPU/RSS mean ба peak, шаардлагатай бол system-wide CPU/memory, queue length timeline, batch size timeline, completed/dropped/unfinished тоо, actual arrival rate, нийт хугацаа. Түүхий хэмжилт CSV-д хадгалагдаж, давталтын mean ба standard deviation-ийг графикт үзүүлнэ.

Ubuntu төхөөрөмжийн CPU, RAM, OS, Python болон package хувилбар, туршилтын тохиргоог run metadata-д тэмдэглэх ёстой. Хэмжилт цуглараагүй тул preliminary numeric result одоогоор байхгүй. Онолын хүлээлтийг хэмжсэн үр дүнгээс тусад нь тайлбарлана.
