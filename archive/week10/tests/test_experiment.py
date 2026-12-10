import asyncio

from src.experiment import RunConfig, arrival_schedule, configurations, run_one, target_rate


def test_arrival_schedule_is_seed_reproducible():
    a = arrival_schedule("variable", .4, 123)
    b = arrival_schedule("variable", .4, 123)
    assert a == b
    assert a == sorted(a)


def test_scenario_target_rates():
    assert target_rate("low", .2, 1) == 100
    assert target_rate("medium", .2, 1) == 1000
    assert target_rate("high", .2, 1) == 5000
    assert target_rate("burst", .1, 1) == 1000
    assert target_rate("burst", .9, 1) == 10000
    assert 500 <= target_rate("variable", .5, 1) <= 8000


def test_full_matrix_has_three_repeats_and_all_fixed_sizes():
    configs = configurations("low", .1, 3)
    assert len(configs) == 21
    assert len({c.seed for c in configs if c.repeat == 0}) == 1
    assert {c.fixed_batch_size for c in configs if c.algorithm == "fixed"} == {1, 10, 50, 100, 500}


def test_short_run_accounts_for_generated_events():
    async def run():
        return await run_one(RunConfig("low", "fixed", duration_sec=.15,
                                       fixed_batch_size=10, warmup_events=1,
                                       monitor_interval_sec=.01, seed=42))
    row, samples, _ = asyncio.run(run())
    assert row["completed_events"] + row["dropped_events"] + row["unfinished_events"] == row["generated_events"]
    assert row["actual_arrival_rate_events_sec"] == row["admitted_events"] / .15
    assert samples
