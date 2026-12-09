"""rtids-run: the experiment grid.

1. steady  - for each main detector, deadline and scheduling policy, push the arrival
             rate from 10% to 300% of the most the detector can sustain on this machine
             while still meeting that deadline (batches no longer than half the deadline),
             and record deadline misses, latency and on-time detection.
2. flood   - the smoke-screen attack: background traffic at 30% of the autoencoder's
             capacity, a DoS/DDoS flood of 0x-8x that load from t=3 s to t=7 s, and quiet
             attacks trickling in throughout. How many quiet attacks are caught on time
             during the flood, under each policy?

Rates are expressed relative to each detector's measured capacity, so the experiment
means the same thing on a fast desktop and a slow laptop.

    rtids-run                 # full grid (a few minutes)
    rtids-run --quick         # smaller grid for a smoke test
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .sim import Policy, ServiceModel, metrics, simulate
from .traces import FLOOD, STEALTH, flood, steady

LOAD_FACTORS = [0.1, 0.25, 0.5, 0.75, 0.9, 1.0, 1.25, 1.5, 2.0, 3.0]
POLICIES = ["fifo", "batch:256:5", "deadline", "deadline+tree", "deadline+zmax"]
DEADLINES_MS = [10, 50, 200]
FLOOD_MULTIPLIERS = [0, 1, 2, 4, 8]


def run_one(trace, verdicts, policy, main_name, models, deadline_s, workers, bmax):
    fb = policy.fallback
    finish, used = simulate(trace.t, policy, models[main_name], deadline_s,
                            fallback=models.get(fb), workers=workers, bmax=bmax)
    v = verdicts.iloc[trace.idx]
    fb_flags = v[f"flag_{fb}"].to_numpy() if f"flag_{fb}" in v else np.zeros(len(v), bool)
    args = (trace.t, finish, used, deadline_s, v["is_attack"].to_numpy(), v[f"flag_{main_name}"].to_numpy(), fb_flags)
    return finish, used, args


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results", default="results", help="folder with service_times.csv and verdicts.parquet")
    ap.add_argument("--detectors", default="ae,rf,if", help="main detectors to test (tree and zmax are the fallbacks)")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--bmax", type=int, default=4096)
    ap.add_argument("--duration", type=float, default=4.0, help="seconds of simulated traffic per steady run")
    ap.add_argument("--max-flows", type=int, default=1_500_000, help="shorten runs that would exceed this")
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args(argv)

    res = Path(args.results)
    table = pd.read_csv(res / "service_times.csv")
    verdicts = pd.read_parquet(res / "verdicts.parquet")
    names = [d for d in args.detectors.split(",") if d in set(table["detector"])]
    models = {d: ServiceModel.from_table(table, d) for d in set(table["detector"])}
    missing = [f for f in ("tree", "zmax") if f not in models or f"flag_{f}" not in verdicts]
    if missing:
        raise SystemExit(f"no timings/verdicts for fallback(s) {missing}: re-run rtids-bench and rtids-score")

    loads = [0.25, 1.0, 2.0] if args.quick else LOAD_FACTORS
    deadlines = [50] if args.quick else DEADLINES_MS
    seeds = 1 if args.quick else args.seeds
    # Capacity that can still meet each deadline (batches no longer than half the deadline).
    capacity = {d: {D: models[d].capacity(args.bmax, max_cost=D / 2e3) * args.workers for D in deadlines} for d in names}
    print("deadline-feasible capacity (flows/s):", {d: {D: round(c) for D, c in v.items()} for d, v in capacity.items()})

    # ---- 1. steady load -------------------------------------------------------
    rows, t0 = [], time.time()
    for d in names:
        for D in deadlines:
            if capacity[d][D] == 0:
                print(f"  {d}: even one flow takes longer than half of {D} ms; skipped")
                continue
            for lf in loads:
                rate = capacity[d][D] * lf
                duration = min(args.duration, args.max_flows / rate)
                for seed in range(seeds):
                    trace = steady(verdicts, rate, duration, np.random.default_rng(seed))
                    for p in POLICIES:
                        _, _, margs = run_one(trace, verdicts, Policy.parse(p), d, models, D / 1e3, args.workers, args.bmax)
                        rows.append({"detector": d, "load": lf, "rate": rate, "deadline_ms": D, "policy": p,
                                     "seed": seed, **metrics(*margs)})
        print(f"  steady {d}: done ({time.time() - t0:.0f}s)", flush=True)
    steady_df = pd.DataFrame(rows)
    steady_df.to_csv(res / "steady.csv", index=False)

    # ---- 2. smoke-screen flood ------------------------------------------------
    rows, timeline = [], []
    if "ae" in names:
        base = models["ae"].capacity(args.bmax, max_cost=0.025) * args.workers * 0.3
        mults = [0, 4] if args.quick else FLOOD_MULTIPLIERS
        for m in mults:
            for seed in range(seeds):
                trace = flood(verdicts, base, m, np.random.default_rng(100 + seed))
                in_burst = (trace.t >= 3.0) & (trace.t < 7.0)
                for p in POLICIES:
                    finish, used, margs = run_one(trace, verdicts, Policy.parse(p), "ae", models, 0.05, args.workers, args.bmax)
                    for subset, mask in (("all", None), ("stealth_in_burst", (trace.tag == STEALTH) & in_burst),
                                         ("flood", trace.tag == FLOOD)):
                        rows.append({"multiplier": m, "policy": p, "seed": seed, "subset": subset,
                                     **metrics(*margs, mask=mask)})
                    if seed == 0 and m == max(mults):
                        timeline.append(_timeline(trace, finish, used, margs, p))
        pd.DataFrame(rows).to_csv(res / "flood.csv", index=False)
        if timeline:
            pd.concat(timeline).to_csv(res / "flood_timeline.csv", index=False)

    (res / "run_info.json").write_text(json.dumps({
        "deadline_feasible_capacity_flows_per_s": {d: {str(D): c for D, c in v.items()} for d, v in capacity.items()}, "workers": args.workers, "bmax": args.bmax,
        "loads": loads, "deadlines_ms": deadlines, "policies": POLICIES, "seeds": seeds,
    }, indent=2))
    print(f"wrote steady.csv, flood.csv, flood_timeline.csv to {res}  ({time.time() - t0:.0f}s)  ->  next: rtids-report")


def _timeline(trace, finish, used, margs, policy, step=0.1):
    """Per-100 ms: arrivals, share missed, and quiet attacks caught on time."""
    from .sim import DROPPED, FALLBACK

    t, _, _, D, is_atk, f_main, f_fb = margs
    on_time = (used != DROPPED) & (finish - t <= D + 1e-12)
    caught = on_time & np.where(used == FALLBACK, f_fb, f_main).astype(bool)
    bins = np.floor(t / step).astype(int)
    df = pd.DataFrame({"bin": bins, "on_time": on_time, "stealth": trace.tag == STEALTH, "caught": caught})
    g = df.groupby("bin")
    out = pd.DataFrame({
        "time_s": g.size().index * step,
        "arrivals_per_s": g.size().to_numpy() / step,
        "miss_rate": 1 - g["on_time"].mean().to_numpy(),
    })
    st = df[df["stealth"]].groupby("bin")["caught"].agg(["sum", "count"])
    out = out.merge(st.rename(columns={"sum": "stealth_caught", "count": "stealth_total"}),
                    left_on=g.size().index, right_index=True, how="left").fillna(0)
    out["policy"] = policy
    return out[["policy", "time_s", "arrivals_per_s", "miss_rate", "stealth_caught", "stealth_total"]]


if __name__ == "__main__":
    main()
