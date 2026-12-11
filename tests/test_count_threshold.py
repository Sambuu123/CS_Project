"""RA-K: start a batch when the cost-optimal number of events is waiting."""

import math
import unittest

from streambatch import (AdaptiveConfig, BatchGenerator, CountThresholdController, FIFOEventQueue, OptimalWaitController,
                         SimulationConfig, optimal_count, run_simulation, standard_workloads)
from streambatch.controllers import ControlSnapshot
from streambatch.simulator import _Event


def snapshot(**kw):
    base = dict(now_ms=100.0, queue_length=0, queue_growth=0, oldest_wait_ms=0.0, recent_p95_latency_ms=0.0,
                cpu_utilization=0.5, memory_bytes=0, memory_budget_bytes=1_000_000, arrivals=90, interval_ms=100.0)
    return ControlSnapshot(**{**base, **kw})


class OptimalCountTests(unittest.TestCase):
    def test_matches_brute_force(self):
        for rate in (0.05, 0.2, 0.9, 1.6):
            for h, c in ((2, .48), (6, .4), (.5, .48), (2, .9)):
                for alpha in (5, 20, 100):
                    cost = lambda k: (k - 1) / (2 * rate) + c * k + alpha * h / k
                    best = min(range(1, 500), key=cost)
                    self.assertLessEqual(cost(optimal_count(rate, h, c, alpha)) / cost(best), 1.01)

    def test_degenerate_inputs(self):
        self.assertEqual(optimal_count(0, 2, .48, 20), 1)
        self.assertEqual(optimal_count(0.9, 0, .48, 20), 1)
        self.assertEqual(optimal_count(0.9, 2, .48, 0), 1)

    def test_grows_with_cpu_price(self):
        ks = [optimal_count(0.9, 2, .48, a) for a in (5, 20, 50, 100)]
        self.assertEqual(ks, [3, 6, 10, 14])


class TriggerTests(unittest.TestCase):
    def test_trigger_starts_batch_before_it_is_full(self):
        queue = FIFOEventQueue()
        for i in range(5):
            queue.append(_Event(i, 0.0))
        self.assertFalse(BatchGenerator.ready(queue, 1.0, AdaptiveConfig(128, 25.0)))
        self.assertFalse(BatchGenerator.ready(queue, 1.0, AdaptiveConfig(128, 25.0, 6)))
        self.assertTrue(BatchGenerator.ready(queue, 1.0, AdaptiveConfig(128, 25.0, 5)))
        self.assertTrue(BatchGenerator.ready(queue, 25.0, AdaptiveConfig(128, 25.0, 6)))

    def test_default_is_unchanged(self):
        self.assertEqual(AdaptiveConfig(32, 20.0), AdaptiveConfig(32, 20.0, None))


class ControllerTests(unittest.TestCase):
    def make(self, batch=128):
        return CountThresholdController(AdaptiveConfig(batch, 25.0), memory_budget_bytes=1_000_000)

    def test_sets_trigger_and_keeps_safety_timer(self):
        config = self.make().update(snapshot())
        self.assertEqual(config, AdaptiveConfig(128, 25.0, 6))

    def test_trigger_never_exceeds_batch(self):
        c = CountThresholdController(AdaptiveConfig(8, 25.0), memory_budget_bytes=1_000_000, cpu_weight=5000.0)
        config = c.update(snapshot())
        self.assertLessEqual(config.trigger, config.batch_size)

    def test_all_events_complete_and_cost_is_below_the_wait_rule(self):
        workload = standard_workloads()[0]
        cost = {}
        for kind in (CountThresholdController, OptimalWaitController):
            wait = 25.0 if kind is CountThresholdController else 20.0
            r = run_simulation(workload, 7, lambda cfg: kind(AdaptiveConfig(128, wait), cfg.memory_budget_bytes),
                               config=SimulationConfig())
            self.assertEqual(r.generated_events, r.completed_events)
            busy = r.modeled_cpu_utilization * r.simulated_elapsed_ms / r.completed_events
            cost[kind] = r.mean_latency_ms + 20 * busy
        self.assertLess(cost[CountThresholdController], cost[OptimalWaitController])


if __name__ == "__main__":
    unittest.main()
