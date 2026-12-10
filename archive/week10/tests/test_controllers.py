from src.controllers import QueueBatchController, ResourceAwareBatchController


def test_queue_controller_grows_on_queue_growth_and_respects_bounds():
    c = QueueBatchController(initial=4, minimum=2, maximum=6,
                             high_queue=8, low_queue=2,
                             growth_threshold_per_sec=5, cooldown_sec=0)
    assert c.observe(1, now=1) == 4
    assert c.observe(10, now=2) == 5
    assert c.adjustments[-1].reason == "queue high or growing rapidly"
    assert c.observe(20, now=3) == 6
    assert c.observe(30, now=4) == 6


def test_queue_controller_hysteresis_and_cooldown():
    c = QueueBatchController(initial=10, minimum=1, maximum=20,
                             high_queue=20, low_queue=5, cooldown_sec=10)
    c.observe(0, now=1)
    assert c.current == 10
    c.observe(0, now=2)
    assert c.current == 8
    c.observe(30, now=3)
    assert c.current == 8


def test_resource_controller_latency_pressure_reduces_with_explanation():
    c = ResourceAwareBatchController(initial=10, minimum=2, maximum=20,
                                      target_latency_ms=50, cooldown_sec=0)
    assert c.observe(cpu_pct=30, process_memory_mb=50, queue_length=0,
                     queue_growth_per_sec=0, recent_latency_ms=100, now=1) == 8
    assert "latency" in c.decisions[-1].reason
    assert c.decisions[-1].measurements["process_memory_mb"] == 50


def test_high_cpu_alone_does_not_force_batch_decrease():
    c = ResourceAwareBatchController(initial=10, cpu_high_pct=70,
                                      target_latency_ms=100, cooldown_sec=0)
    assert c.observe(cpu_pct=95, process_memory_mb=30, queue_length=0,
                     queue_growth_per_sec=0, recent_latency_ms=20, now=1) == 10
    assert "workload-dependent" in c.decisions[-1].reason


def test_resource_controller_grows_only_with_queue_and_headroom():
    c = ResourceAwareBatchController(initial=10, minimum=1, maximum=12,
                                      target_latency_ms=100, queue_high=5,
                                      memory_limit_mb=100, cooldown_sec=0)
    assert c.observe(cpu_pct=20, process_memory_mb=50, queue_length=8,
                     queue_growth_per_sec=10, recent_latency_ms=20, now=1) == 12
    assert c.decisions[-1].new_batch_size == 12


def test_resource_controller_records_cooldown_observations():
    c = ResourceAwareBatchController(initial=10, target_latency_ms=10, cooldown_sec=10)
    c.observe(cpu_pct=10, process_memory_mb=10, queue_length=0,
              queue_growth_per_sec=0, recent_latency_ms=30, now=1)
    c.observe(cpu_pct=10, process_memory_mb=10, queue_length=0,
              queue_growth_per_sec=0, recent_latency_ms=30, now=2)
    assert len(c.decisions) == 2
    assert "cooldown" in c.decisions[-1].reason
