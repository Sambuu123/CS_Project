# Attempt 1 — discarded (machine speed changed mid-run)

The laptop's power profile switched from power-saver to performance around run 195 of 320
(not caused by the experiment). Process CPU per event dropped from ~1.38 ms to ~0.50 ms for
every policy, and calibration gave c = 1.18 ms before vs 0.42 ms after. Because the run order
was shuffled, the paired runs of one seed fall into different speed regimes, so paired
comparisons are invalid. Kept for transparency; not used in the thesis. The study was repeated
with the platform profile recorded for every run.
