"""Arrival traces built from real CIC-IDS2017 test flows.

The MachineLearningCSV files have no usable arrival times, so traffic timing is
synthetic while the flows themselves (features, labels, detector verdicts) are real:

steady   Poisson arrivals at a fixed rate, flows drawn from the test set's natural mix.

flood    "smoke screen": normal background traffic, plus
         - a DoS/DDoS flood that multiplies the load for a few seconds, and
         - a trickle of quieter attacks (PortScan, brute force, web, bot) throughout.
         The research question is whether the flood blinds the detector to the
         quiet attacks that arrive while it is overloaded.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

FLOOD_FAMILIES = ("DoS", "DDoS")
STEALTH_FAMILIES = ("PortScan", "BruteForce", "WebAttack", "Bot")
BACKGROUND, FLOOD, STEALTH = 0, 1, 2


@dataclass
class Trace:
    t: np.ndarray        # arrival times (s), sorted
    idx: np.ndarray      # row in the verdicts table
    tag: np.ndarray      # BACKGROUND / FLOOD / STEALTH


def _poisson(rng, rate, t0, t1) -> np.ndarray:
    n = rng.poisson(rate * (t1 - t0))
    return np.sort(rng.uniform(t0, t1, n))


def _sort(parts) -> Trace:
    t = np.concatenate([p[0] for p in parts])
    order = np.argsort(t, kind="stable")
    return Trace(t[order], np.concatenate([p[1] for p in parts])[order], np.concatenate([p[2] for p in parts])[order])


def steady(verdicts: pd.DataFrame, rate: float, duration: float, rng) -> Trace:
    t = _poisson(rng, rate, 0.0, duration)
    idx = rng.integers(0, len(verdicts), len(t))
    return Trace(t, idx, np.full(len(t), BACKGROUND, np.int8))


def flood(verdicts: pd.DataFrame, base_rate: float, multiplier: float, rng, duration: float = 10.0,
          burst=(3.0, 7.0), stealth_rate: float | None = None) -> Trace:
    fam = verdicts["family"].to_numpy()
    benign = np.flatnonzero(fam == "Benign")
    flood_pool = np.flatnonzero(np.isin(fam, FLOOD_FAMILIES))
    stealth_pool = np.flatnonzero(np.isin(fam, STEALTH_FAMILIES))
    if not len(flood_pool) or not len(stealth_pool):
        raise ValueError("verdicts need both flood (DoS/DDoS) and stealth (PortScan/BruteForce/WebAttack/Bot) flows")
    stealth_rate = base_rate * 0.01 if stealth_rate is None else stealth_rate

    bg_t = _poisson(rng, base_rate, 0.0, duration)
    parts = [(bg_t, rng.choice(benign, len(bg_t)), np.full(len(bg_t), BACKGROUND, np.int8))]
    if multiplier > 0:
        fl_t = _poisson(rng, base_rate * multiplier, *burst)
        parts.append((fl_t, rng.choice(flood_pool, len(fl_t)), np.full(len(fl_t), FLOOD, np.int8)))
    st_t = _poisson(rng, stealth_rate, 0.0, duration)
    parts.append((st_t, rng.choice(stealth_pool, len(st_t)), np.full(len(st_t), STEALTH, np.int8)))
    return _sort(parts)
