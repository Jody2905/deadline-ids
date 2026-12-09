"""Checks on the simulator that don't need any trained model."""
import numpy as np
import pandas as pd
import pytest

from rtids.sim import DROPPED, FALLBACK, MAIN, Policy, ServiceModel, metrics, simulate
from rtids.traces import FLOOD, STEALTH, flood, steady

# A detector with 1 ms fixed overhead + 10 us per flow; fallback 0.1 ms + 0.5 us per flow.
MAIN_MODEL = ServiceModel([1, 4096], [1.0 + 0.01, 1.0 + 0.01 * 4096])
FB_MODEL = ServiceModel([1, 4096], [0.1 + 0.0005, 0.1 + 0.0005 * 4096])


def test_service_model_interpolates_and_is_monotone():
    m = ServiceModel([1, 2, 4], [1.0, 0.9, 2.0])   # noisy measurement: 2 looks cheaper than 1
    assert m.cost(2) >= m.cost(1)
    assert m.cost(3) == pytest.approx(0.0015)
    assert m.cost(8) == pytest.approx(0.002 + 4 * 0.0005)


def test_largest_batch_within_budget():
    assert MAIN_MODEL.largest_batch_within(0.0005, 100) == 0
    b = MAIN_MODEL.largest_batch_within(0.002, 10_000)
    assert MAIN_MODEL.cost(b) <= 0.002 < MAIN_MODEL.cost(b + 1)


def test_fifo_at_low_load_latency_is_service_time():
    a = np.arange(100) * 0.1                      # one flow every 100 ms, far below capacity
    finish, used = simulate(a, Policy.parse("fifo"), MAIN_MODEL, 0.05)
    assert (used == MAIN).all()
    np.testing.assert_allclose(finish - a, MAIN_MODEL.cost(1))


def test_deadline_policy_never_returns_a_late_verdict():
    rng = np.random.default_rng(1)
    a = np.sort(rng.uniform(0, 1, 400_000))       # far beyond capacity
    finish, used = simulate(a, Policy.parse("deadline"), MAIN_MODEL, 0.02)
    judged = used == MAIN
    assert judged.any() and (used == DROPPED).any()
    assert np.all(finish[judged] - a[judged] <= 0.02 + 1e-12)


def test_fifo_overload_misses_almost_everything_but_deadline_does_not():
    rng = np.random.default_rng(2)
    a = np.sort(rng.uniform(0, 2, 20_000))        # 10k flows/s; fifo capacity is ~990/s
    atk = np.zeros(len(a), int)
    flags = np.zeros(len(a), bool)
    res = {}
    for p in ("fifo", "deadline", "deadline+fallback"):
        f, u = simulate(a, Policy.parse(p), MAIN_MODEL, 0.05, fallback=FB_MODEL)
        res[p] = metrics(a, f, u, 0.05, atk, flags, flags)
    assert res["fifo"]["miss_rate"] > 0.85
    assert res["deadline"]["miss_rate"] < 0.05
    assert res["deadline+fallback"]["miss_rate"] <= res["deadline"]["miss_rate"]


def test_fallback_replaces_drops_under_heavy_overload():
    rng = np.random.default_rng(3)
    a = np.sort(rng.uniform(0, 1, 600_000))
    f1, u1 = simulate(a, Policy.parse("deadline"), MAIN_MODEL, 0.01)
    f2, u2 = simulate(a, Policy.parse("deadline+fallback"), MAIN_MODEL, 0.01, fallback=FB_MODEL)
    assert (u2 == FALLBACK).any()
    assert (u1 == DROPPED).mean() > 0.5                 # main detector alone can't keep up
    assert (u2 == DROPPED).mean() < 0.05                # the fallback judges almost everything


def test_deadline_policy_keeps_near_full_throughput_under_overload():
    """Shedding the oldest flows (not batching from them) keeps batches large, so the
    detector still judges about as many flows per second as it can sustain."""
    rng = np.random.default_rng(5)
    a = np.sort(rng.uniform(0, 1, 400_000))
    f, u = simulate(a, Policy.parse("deadline"), MAIN_MODEL, 0.05)
    judged_per_s = (u == MAIN).sum()
    best = max(b / MAIN_MODEL.cost(b) for b in range(1, 4097, 64) if MAIN_MODEL.cost(b) <= 0.025)
    assert judged_per_s > 0.8 * best


def test_batch_policy_respects_size_and_wait():
    a = np.array([0.0, 0.001, 0.002, 0.5])
    f, u = simulate(a, Policy.parse("batch:2:5"), MAIN_MODEL, 1.0)
    assert f[0] == f[1] == pytest.approx(0.001 + MAIN_MODEL.cost(2))
    assert f[3] == pytest.approx(0.505 + MAIN_MODEL.cost(1))      # waited 5 ms for a partner that never came


def test_metrics_counts_fallback_verdicts():
    a = np.array([0.0, 0.0])
    finish = np.array([0.001, 0.001])
    used = np.array([MAIN, FALLBACK], np.int8)
    m = metrics(a, finish, used, 0.01, np.array([1, 1]), np.array([False, False]), np.array([True, True]))
    assert m["ontime_recall"] == 0.5 and m["fallback_share"] == 0.5


def test_traces():
    v = pd.DataFrame({"family": ["Benign"] * 50 + ["DDoS"] * 5 + ["PortScan"] * 5})
    rng = np.random.default_rng(0)
    s = steady(v, 1000, 2.0, rng)
    assert np.all(np.diff(s.t) >= 0) and 1800 < len(s.t) < 2200
    f = flood(v, 1000, 4, rng, duration=10, burst=(3, 7))
    fl = f.t[f.tag == FLOOD]
    assert fl.min() >= 3 and fl.max() <= 7 and 14_000 < len(fl) < 18_000
    assert (v["family"].to_numpy()[f.idx[f.tag == STEALTH]] == "PortScan").all()


def test_capacity_respects_deadline():
    m = ServiceModel([1, 1024, 4096], [1.0, 20.0, 80.0])
    assert m.capacity(4096) == pytest.approx(4096 / 0.08)
    assert m.capacity(4096, max_cost=0.025) == pytest.approx(1024 / 0.02)   # 4096 takes longer than 25 ms
    assert m.capacity(4096, max_cost=0.0005) == 0.0


def test_fallback_drops_flows_it_cannot_save():
    """Under extreme overload, the fallback must not waste time on expired flows,
    so the system keeps up instead of falling further and further behind."""
    rng = np.random.default_rng(4)
    a = np.sort(rng.uniform(0, 1, 3_000_000))                    # beyond even the fallback's capacity
    f, u = simulate(a, Policy.parse("deadline+fallback"), MAIN_MODEL, 0.01, fallback=FB_MODEL)
    judged = u != DROPPED
    assert (u == DROPPED).any() and (u == FALLBACK).any()
    assert np.all(f[judged] - a[judged] <= 0.01 + 1e-12)        # nothing judged late
    late_half = a > 0.5
    assert (judged & late_half).mean() > 0.2                     # still judging flows at the end: no runaway backlog


def test_calibrated_model():
    m = ServiceModel([1, 2, 4, 8], [1.0, 1.2, 1.5, 2.0]).calibrated({0: 3.0, 2: 1.5})
    assert m.cost(1) == pytest.approx(0.003)            # bucket 0 measured: 3x
    assert m.cost(2) == pytest.approx(0.0036)           # bucket 1 not measured: nearest is 0 (tie -> lower)
    assert m.cost(8) >= m.cost(4) >= m.cost(2)          # bucket 3 uses bucket 2's 1.5x, kept non-decreasing
