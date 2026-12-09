"""Discrete-event simulation of a flow-based IDS that must judge every flow before a deadline.

Model
-----
* Flows arrive over time (an *arrival trace*, see traces.py). Flow i arrives at a[i]
  and must be judged by a[i] + D, where D is the deadline (e.g. 50 ms). A verdict
  that comes later is useless for blocking, so it counts as a miss.
* One or more workers take flows from a single queue. Judging a batch of b flows
  costs cost(b) seconds, measured on this machine by rtids-bench.
* Because every flow gets the same relative deadline, first-in-first-out order is
  also earliest-deadline-first (EDF) order, which is optimal for meeting deadlines
  on one processor when the system is not overloaded.

Scheduling policies
-------------------
fifo                one flow at a time, in arrival order (no batching).
batch:N:T           classic micro-batching: wait until N flows are queued or the oldest
                    has waited T ms, then judge them together.
deadline            deadline-aware batching: when a worker is free, judge every waiting flow
                    in one batch if that finishes before the oldest one's deadline. If not
                    (overload), judge the largest group of the *newest* waiting flows that
                    can all still make their deadlines, and drop the older ones unjudged
                    (load shedding: never spend time on work that will be late anyway).
deadline+fallback   as above, but under overload the round is handed to the cheap fallback
                    detector (zmax), which can clear the whole queue in time: a weaker
                    verdict on time instead of none (graceful degradation, the
                    "imprecise computation" idea from real-time systems). The main
                    detector takes over again as soon as the queue fits its deadline.
"""
from __future__ import annotations

import heapq
from dataclasses import dataclass

import numpy as np
import pandas as pd

MAIN, FALLBACK, DROPPED = 1, 2, 0


class ServiceModel:
    """cost(b): seconds to judge a batch of b flows, interpolated from measured medians."""

    def __init__(self, batches, median_ms):
        order = np.argsort(batches)
        self.b = np.asarray(batches, dtype=float)[order]
        self.t = np.asarray(median_ms, dtype=float)[order] / 1e3
        self.t = np.maximum.accumulate(self.t)          # a bigger batch never costs less
        self.per_flow_tail = self.t[-1] / self.b[-1]

    @classmethod
    def from_table(cls, table: pd.DataFrame, detector: str) -> "ServiceModel":
        t = table[table["detector"] == detector]
        if t.empty:
            raise KeyError(f"no timings for detector {detector!r} in service_times.csv")
        return cls(t["batch"].to_numpy(), t["median_ms"].to_numpy())

    def cost(self, b: int) -> float:
        if b <= self.b[-1]:
            return float(np.interp(b, self.b, self.t))
        return float(self.t[-1] + (b - self.b[-1]) * self.per_flow_tail)

    def capacity(self, bmax: int, max_cost: float | None = None) -> float:
        """Best sustainable throughput (flows/s) with batches up to bmax.

        With max_cost, only batches that take at most that long count. Use max_cost =
        deadline / 2 for the throughput that can still meet a deadline: a flow may wait
        for one batch to finish and then ride in the next.
        """
        sizes = [int(s) for s in self.b if s <= bmax and (max_cost is None or self.cost(int(s)) <= max_cost)]
        if not sizes:
            return 0.0
        return float(max(s / self.cost(s) for s in sizes))

    def calibrated(self, ratio_by_bucket: dict[int, float]) -> "ServiceModel":
        """Multiply each measured batch cost by how much more it really cost inside the
        real-time loop (ratio per power-of-two batch size, measured by live.py).
        Batch sizes never observed live use the nearest observed size's ratio."""
        known = np.array(sorted(ratio_by_bucket))
        ratios = []
        for b in self.b:
            bucket = int(np.floor(np.log2(b)))
            nearest = known[np.argmin(np.abs(known - bucket))]
            ratios.append(ratio_by_bucket[int(nearest)])
        return ServiceModel(self.b, self.t * np.array(ratios) * 1e3)

    def largest_batch_within(self, budget_s: float, limit: int) -> int:
        """Largest b <= limit with cost(b) <= budget (0 if even one flow doesn't fit)."""
        if limit < 1 or self.cost(1) > budget_s:
            return 0
        lo, hi = 1, limit
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.cost(mid) <= budget_s:
                lo = mid
            else:
                hi = mid - 1
        return lo


@dataclass
class Policy:
    kind: str                # fifo | batch | deadline | deadline+fallback
    batch_n: int = 64
    batch_wait_s: float = 0.005
    fallback: str = "tree"   # which fallback detector, for deadline+fallback

    @classmethod
    def parse(cls, text: str) -> "Policy":
        """fifo, batch:N:WAIT_MS, deadline, deadline+fallback, or deadline+<detector> (e.g. deadline+zmax)."""
        if text.startswith("batch:"):
            _, n, wait_ms = text.split(":")
            return cls("batch", int(n), float(wait_ms) / 1e3)
        if text in ("fifo", "deadline"):
            return cls(text)
        if text.startswith("deadline+"):
            name = text.split("+", 1)[1]
            return cls("deadline+fallback", fallback="tree" if name == "fallback" else name)
        raise ValueError(f"unknown policy {text!r}")

    def __str__(self) -> str:
        if self.kind == "batch":
            return f"batch:{self.batch_n}:{self.batch_wait_s * 1e3:g}"
        return f"deadline+{self.fallback}" if self.kind == "deadline+fallback" else self.kind


def max_feasible_suffix(a, lo: int, hi: int, start: float, deadline_s: float, model: ServiceModel, bmax: int) -> int:
    """Largest k (<= bmax) such that the newest k flows in a[lo:hi], judged together starting
    at `start`, all finish before their deadlines. The oldest of them has the least time
    left, so it is the only one to check. Feasibility shrinks as k grows: binary search."""
    best, low, high = 0, 1, min(hi - lo, bmax)
    while low <= high:
        k = (low + high) // 2
        if a[hi - k] + deadline_s >= start + model.cost(k):
            best, low = k, k + 1
        else:
            high = k - 1
    return best


def plan_deadline(a, head: int, avail_end: int, start: float, deadline_s: float, main: ServiceModel,
                  fallback: ServiceModel | None, bmax: int) -> tuple[int, int, int, int]:
    """One scheduling decision for the deadline-aware policies.

    Returns (drop_hi, kind, lo, hi): drop flows [head, drop_hi), judge [lo, hi) with `kind`.
      1. If every waiting flow fits in one main-detector batch before the oldest deadline, judge them all.
      2. Otherwise (overload), with a fallback: switch to the fallback for this round and apply
         the same rule with its much smaller cost.
      3. Otherwise: judge the largest group of the newest waiting flows that can all still make
         their deadlines, and drop the older ones (load shedding).
    """
    k_all = avail_end - head
    if k_all <= bmax and a[head] + deadline_s >= start + main.cost(k_all):
        return head, MAIN, head, avail_end
    model, kind = (fallback, FALLBACK) if fallback is not None else (main, MAIN)
    if k_all <= bmax and a[head] + deadline_s >= start + model.cost(k_all):
        return head, kind, head, avail_end
    k = max_feasible_suffix(a, head, avail_end, start, deadline_s, model, bmax)
    return avail_end - k, kind, avail_end - k, avail_end


def simulate(arrivals: np.ndarray, policy: Policy, main: ServiceModel, deadline_s: float,
             fallback: ServiceModel | None = None, workers: int = 1, bmax: int = 4096) -> tuple[np.ndarray, np.ndarray]:
    """Returns (finish_time, used) per flow. used is MAIN, FALLBACK or DROPPED (finish = nan)."""
    a = np.asarray(arrivals, dtype=float)
    n = len(a)
    finish = np.full(n, np.nan)
    used = np.zeros(n, dtype=np.int8)
    free = [0.0] * workers
    heapq.heapify(free)
    head = 0
    cost1 = main.cost(1)

    def arrived_by(t: float) -> int:
        return int(np.searchsorted(a, t, side="right"))

    while head < n:
        w = heapq.heappop(free)
        start = max(w, a[head])

        if policy.kind == "fifo":
            finish[head] = start + cost1
            used[head] = MAIN
            heapq.heappush(free, finish[head])
            head += 1
            continue

        if policy.kind == "batch":
            nth = head + policy.batch_n - 1
            ready = a[head] + policy.batch_wait_s
            if nth < n:
                ready = min(ready, a[nth])
            start = max(w, ready)
            k = min(arrived_by(start) - head, policy.batch_n)
            done = start + main.cost(k)
            finish[head:head + k] = done
            used[head:head + k] = MAIN
            head += k
            heapq.heappush(free, done)
            continue

        # deadline-aware policies
        avail_end = arrived_by(start)
        drop_hi, kind, lo, hi = plan_deadline(a, head, avail_end, start, deadline_s, main,
                                              fallback if policy.kind == "deadline+fallback" else None, bmax)
        used[head:drop_hi] = DROPPED          # finish stays nan
        if hi > lo:
            model = main if kind == MAIN else fallback
            done = start + model.cost(hi - lo)
            finish[lo:hi] = done
            used[lo:hi] = kind
            heapq.heappush(free, done)
        else:
            heapq.heappush(free, w)           # nothing judged: the worker spent no time
        head = max(drop_hi, hi)

    return finish, used


def metrics(arrivals, finish, used, deadline_s, is_attack, flag_main, flag_fallback, mask=None) -> dict:
    """Summary of one run. `mask` restricts the counts to a subset of flows (e.g. stealth attacks)."""
    a = np.asarray(arrivals)
    sel = np.ones(len(a), bool) if mask is None else np.asarray(mask)
    lat = finish - a
    on_time = (used != DROPPED) & (lat <= deadline_s + 1e-12)
    verdict = np.where(used == FALLBACK, flag_fallback, flag_main).astype(bool)
    caught = on_time & verdict
    atk = (np.asarray(is_attack) == 1) & sel
    ben = (np.asarray(is_attack) == 0) & sel
    judged = (used != DROPPED) & sel
    out = {
        "flows": int(sel.sum()),
        "miss_rate": float(1 - on_time[sel].mean()) if sel.any() else np.nan,
        "dropped": float((used[sel] == DROPPED).mean()) if sel.any() else np.nan,
        "fallback_share": float((used[sel] == FALLBACK).mean()) if sel.any() else np.nan,
        "p50_ms": float(np.nanpercentile(lat[judged], 50) * 1e3) if judged.any() else np.nan,
        "p99_ms": float(np.nanpercentile(lat[judged], 99) * 1e3) if judged.any() else np.nan,
        "ontime_recall": float(caught[atk].mean()) if atk.any() else np.nan,
        "ontime_fpr": float(caught[ben].mean()) if ben.any() else np.nan,
        "attacks": int(atk.sum()),
    }
    return out
