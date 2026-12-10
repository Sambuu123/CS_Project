# Системийн архитектур

Системийн урсгал: synthetic generator → bounded asyncio queue → batch collector → ижил processor → metrics collector → CSV/зураг. Resource monitor нь process түвшний CPU, RSS memory-г system-wide хэмжилтээс тусад нь тэмдэглэнэ. Хэмжилтийн цаг monotonic байна.

Stage 2-д generator (`src/events.py`), bounded queue (`src/queueing.py`), fixed batch collection (`src/batching.py`), event/metric суурь (`src/metrics.py`) хийгдсэн. Processor lifecycle, resource monitor, adaptive controllers, runner, CSV болон graph дараагийн үе шатанд хийгдэнэ.
