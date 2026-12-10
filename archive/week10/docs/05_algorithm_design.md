# Алгоритмын зохиомж

**A — Fixed batching:** тохируулсан хэмжээний event цуглуулна; эхний event ирснээс хойш max wait дуусвал дутуу batch-ийг буцаана. Энэ нь бага rate үед хязгааргүй хүлээхээс сэргийлнэ.

**B — Queue-based adaptive:** queue length болон богино хугацааны өсөлтийг хэмжиж, min/max хязгаарт batch size сонгоно. Өсөх/буурах босгыг hysteresis-ээр салгаж oscillation-ийг багасгана. Хэрэгжүүлэлт Stage 3.

**C — Resource-aware:** CPU, process memory, queue, recent latency болон latency target-ийг хамтад нь авч үзнэ. Хэт latency эсвэл ойртсон memory pressure үед batch-ийг болгоомжтой бууруулах; нөөц headroom ба дарааллын өсөлттэй, latency target хангагдсан үед хэмжээг нэмэх анхны heuristic төлөвлөсөн. CPU ихсэх нь жижиг batch заавал CPU-г багасгана гэсэн үг биш тул CPU-г зөвхөн нэг чиглэлийн дүрэм болгохгүй. Smoothing/hysteresis/cooldown ба adjustment бүрийн audit log шаардлагатай. Хэрэгжүүлэлт Stage 4.
