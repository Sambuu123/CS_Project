# Судалгааны арга зүй

Локал Ubuntu орчинд Python 3.11+, asyncio, psutil, NumPy, Pandas, Matplotlib ашигласан туршилтын prototype хэрэгжүүлнэ. Оролтын synthetic stream нь Poisson inter-arrival загвар ашиглаж, random seed-ийг тохируулж болно. Хүссэн rate-ийг хэмжсэн rate гэж үзэхгүй; admission цагийн тэмдэглэгээгээр бодит rate тооцно.

Харьцуулах арга: A) fixed sizes 1, 10, 50, 100, 500 ба хамгийн их batch wait; B) queue length/growth дээр hysteresis-тэй тохируулга; C) CPU, process memory, queue length, recent latency болон target latency-г хослуулсан heuristic. Бүгд ижил bounded queue, processor workload, duration болон давталтын нөхцөл ашиглана.

Latency-ийн тодорхойлолт: үйл явдал bounded queue-д амжилттай орсон monotonic timestamp-ээс боловсруулалт дууссан monotonic timestamp хүртэл. Queue дүүрсэн үеийн admission нь dropped; гүйцэтгээгүй admitted event-үүдийг unfinished гэж тайлагнана. Туршилт бүр дуусахдаа queue-г drain хийх буюу unfinished тоог тэмдэглэх ёстой. Хамгийн багадаа гурван seed-тэй давталт төлөвлөсөн; үр дүнг CSV-д түүхий давталт болон mean/std байдлаар хадгална.

Уран зохиолын тоймд эх сурвалжийг баталгаажуулах ажил үлдсэн. Одоогоор баталгаагүй эшлэл болон туршилтын хэмжилт оруулаагүй.
