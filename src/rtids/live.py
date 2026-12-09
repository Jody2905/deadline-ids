"""rtids-live: run the real detector in real time and check the simulator against it.

The simulator assumes a batch costs what rtids-bench measured. Inside a real-time loop
a batch can cost more: gathering flows into the batch, Python's scheduling loop, the
operating system's timer and thread scheduling, caches. So this command:

1. Calibrates: runs the real detector in a real-time loop at light, medium and heavy load
   for a few seconds, logs every batch's benchmark and actual cost, and works out the
   ratio actual / benchmark for each batch size.
2. Validates: for several loads and policies, replays the same arrival trace against the
   real preprocessing + model on the wall clock (scheduling with the calibrated costs),
   and compares deadline misses and latency with two simulations of the same trace:
   one using the benchmark costs, one using the calibrated costs.

Every batch is logged to results/live_batches.csv, so you can see where time went.
A flow becomes available when the clock passes its arrival time, as if the flow meter
had just exported it into a buffer.

    rtids-live --ae-ids ../ae-ids-cicids2017
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .bench import set_threads
from .models import Artifacts, load_detectors, load_flows
from .sim import FALLBACK, MAIN, Policy, ServiceModel, metrics, plan_deadline, simulate
from .traces import steady


def run_live(X, trace, policy: Policy, main_det, fb_det, est_main: ServiceModel, est_fb: ServiceModel,
             deadline_s: float, bmax: int, log: list | None = None, tag: dict | None = None):
    """Same scheduling rules as sim.simulate, but each batch is really computed on the wall clock."""
    a = trace.t
    n = len(a)
    finish = np.full(n, np.nan)
    used = np.zeros(n, np.int8)
    head = 0
    t0 = time.perf_counter() + 0.05
    clock = lambda: time.perf_counter() - t0

    def judge(det, est, lo, hi, kind):
        started = clock()
        det.score(X[trace.idx[lo:hi]])
        done = clock()
        if log is not None:
            log.append({**(tag or {}), "kind": kind, "batch": hi - lo,
                        "predicted_ms": est.cost(hi - lo) * 1e3, "actual_ms": (done - started) * 1e3})
        return done

    while head < n:
        now = clock()
        if now < a[head]:                       # nothing to do yet: wait for the next arrival
            gap = a[head] - now
            if gap > 0.002:
                time.sleep(gap - 0.001)
            continue
        avail_end = min(int(np.searchsorted(a, now, side="right")), head + bmax)

        if policy.kind == "fifo":
            k = 1
        elif policy.kind == "batch":
            nth = head + policy.batch_n - 1
            ready = a[head] + policy.batch_wait_s
            if nth < n:
                ready = min(ready, a[nth])
            if now < ready:
                continue
            k = min(avail_end - head, policy.batch_n)
        else:
            avail_end = int(np.searchsorted(a, now, side="right"))
            drop_hi, kind, lo, hi = plan_deadline(a, head, avail_end, now, deadline_s, est_main,
                                                  est_fb if policy.kind == "deadline+fallback" else None, bmax)
            if hi > lo:
                if kind == MAIN:
                    finish[lo:hi] = judge(main_det, est_main, lo, hi, "main")
                else:
                    finish[lo:hi] = judge(fb_det, est_fb, lo, hi, "fallback")
                used[lo:hi] = kind
            head = max(drop_hi, hi)                 # [head, drop_hi) dropped: used stays DROPPED
            continue

        finish[head:head + k] = judge(main_det, est_main, head, head + k, "main")
        used[head:head + k] = MAIN
        head += k
    return finish, used


def fit_calibration(log: list[dict]) -> dict[int, float]:
    """Median of actual / benchmark cost for each power-of-two batch size (robust to hiccups)."""
    df = pd.DataFrame(log)
    df["bucket"] = np.floor(np.log2(df["batch"])).astype(int)
    df["ratio"] = df["actual_ms"] / df["predicted_ms"]
    g = df.groupby("bucket")["ratio"].agg(["median", "count"])
    g = g[g["count"] >= 5] if (g["count"] >= 5).any() else g
    return {int(b): float(r) for b, r in g["median"].items()}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ae-ids", default="../ae-ids-cicids2017")
    ap.add_argument("--data"), ap.add_argument("--models"), ap.add_argument("--results")
    ap.add_argument("--out", default="results", help="folder with service_times.csv and verdicts.parquet")
    ap.add_argument("--detector", default="ae")
    ap.add_argument("--loads", default="0.05,0.25,0.5,0.75",
                    help="fractions of the detector's deadline-feasible capacity (after calibration)")
    ap.add_argument("--policies", default="deadline,deadline+tree,batch:256:5")
    ap.add_argument("--fallback", default="tree", help="fallback detector for deadline+fallback (tree or zmax)")
    ap.add_argument("--deadline-ms", type=float, default=50)
    ap.add_argument("--duration", type=float, default=3.0)
    ap.add_argument("--calibrate-seconds", type=float, default=4.0)
    ap.add_argument("--max-flows", type=int, default=600_000)
    ap.add_argument("--bmax", type=int, default=4096)
    ap.add_argument("--threads", type=int, default=1)
    args = ap.parse_args(argv)

    set_threads(args.threads)
    out = Path(args.out)
    art = Artifacts.from_args(args.ae_ids, args.data, args.models, args.results)
    fbs = sorted({Policy.parse(p).fallback for p in args.policies.split(",") if p.startswith("deadline+")} | {args.fallback})
    dets = load_detectors(art, wanted=(args.detector, *fbs))
    df, feats = load_flows(art)
    X = df[feats].to_numpy()
    verdicts = pd.read_parquet(out / "verdicts.parquet")
    table = pd.read_csv(out / "service_times.csv")
    bench = {d: ServiceModel.from_table(table, d) for d in (args.detector, *fbs)}
    D = args.deadline_ms / 1e3
    for d in dets.values():
        d.score(X[:256])   # warm up

    # ---- 1. calibration -------------------------------------------------------
    # Light, medium and heavy load, so batches of many sizes get measured in the real loop.
    log: list[dict] = []
    cap_bench = bench[args.detector].capacity(args.bmax, D / 2)
    for i, lf in enumerate((0.1, 0.5, 0.9)):
        cal_trace = steady(verdicts, cap_bench * lf, args.calibrate_seconds / 3, np.random.default_rng(90 + i))
        run_live(X, cal_trace, Policy.parse("deadline"), dets[args.detector], dets[args.fallback], bench[args.detector],
                 bench[args.fallback], D, args.bmax, log=log, tag={"phase": "calibration", "load": lf})
    ratios = fit_calibration(log)
    cal = {d: m.calibrated(ratios) for d, m in bench.items()}
    cap_cal = cal[args.detector].capacity(args.bmax, D / 2)
    rs = list(ratios.values())
    print("calibration: real batch cost / benchmark, by batch size:")
    print("   " + "  ".join(f"{2 ** b}:{r:.2f}x" for b, r in sorted(ratios.items())))
    print(f"deadline-feasible capacity: benchmark {cap_bench:,.0f} flows/s, calibrated {cap_cal:,.0f} flows/s\n", flush=True)

    # ---- 2. validation --------------------------------------------------------
    rows = []
    for lf in [float(x) for x in args.loads.split(",")]:
        rate = cap_cal * lf
        trace = steady(verdicts, rate, min(args.duration, args.max_flows / rate), np.random.default_rng(7))
        v = verdicts.iloc[trace.idx]
        for p in args.policies.split(","):
            pol = Policy.parse(p)
            fb = pol.fallback if pol.kind == "deadline+fallback" else args.fallback
            flags = (v["is_attack"].to_numpy(), v[f"flag_{args.detector}"].to_numpy(), v[f"flag_{fb}"].to_numpy())
            f_live, u_live = run_live(X, trace, pol, dets[args.detector], dets[fb], cal[args.detector], cal[fb],
                                      D, args.bmax, log=log, tag={"phase": "validation", "load": lf, "policy": p})
            f_b, u_b = simulate(trace.t, pol, bench[args.detector], D, fallback=bench[fb], bmax=args.bmax)
            f_c, u_c = simulate(trace.t, pol, cal[args.detector], D, fallback=cal[fb], bmax=args.bmax)
            res = {}
            for mode, f, u in (("live", f_live, u_live), ("simulated", f_b, u_b), ("calibrated", f_c, u_c)):
                res[mode] = metrics(trace.t, f, u, D, *flags)
                rows.append({"detector": args.detector, "load": lf, "rate": round(rate), "policy": p, "mode": mode, **res[mode]})
            print(f"load {lf:4.2f}  {p:18s}  missed: live {res['live']['miss_rate']:6.1%}  "
                  f"calibrated sim {res['calibrated']['miss_rate']:6.1%}  benchmark sim {res['simulated']['miss_rate']:6.1%}   "
                  f"p99 live {res['live']['p99_ms']:7.2f} ms", flush=True)

    pd.DataFrame(rows).to_csv(out / "live_validation.csv", index=False)
    pd.DataFrame(log).to_csv(out / "live_batches.csv", index=False)
    (out / "live_calibration.json").write_text(json.dumps({
        "ratio_by_batch_size": {str(2 ** b): r for b, r in sorted(ratios.items())},
        "median_ratio": float(np.median(rs)), "min_ratio": float(min(rs)), "max_ratio": float(max(rs)),
        "calibration_batches": sum(r["phase"] == "calibration" for r in log),
        "capacity_benchmark": cap_bench, "capacity_calibrated": cap_cal, "deadline_ms": args.deadline_ms,
    }, indent=2))
    print(f"\nwrote live_validation.csv, live_batches.csv, live_calibration.json to {out}")


if __name__ == "__main__":
    main()
