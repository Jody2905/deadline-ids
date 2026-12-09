"""rtids-bench: measure how long each detector takes to judge a batch of flows.

For batch sizes 1, 2, 4, ... 4096 it times the full path a deployed detector would
run (preprocessing + model) on real test flows, repeats each size, and records the
median and 95th percentile. The simulator (rtids-run) uses these measured costs, so
its results describe *this* machine.

    rtids-bench --ae-ids ../ae-ids-cicids2017 --threads 1
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .models import Artifacts, load_detectors, load_flows


def set_threads(n: int) -> None:
    for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[var] = str(n)
    try:
        import torch

        torch.set_num_threads(n)
    except ImportError:
        pass


def time_batches(score, X: np.ndarray, sizes, repeats: int, budget_s: float, rng) -> list[dict]:
    rows = []
    for b in sizes:
        if b > len(X):
            break
        times = []
        start = time.perf_counter()
        for r in range(repeats):
            i = rng.integers(0, len(X) - b + 1)
            batch = np.ascontiguousarray(X[i:i + b])
            t0 = time.perf_counter()
            score(batch)
            times.append(time.perf_counter() - t0)
            if r >= 4 and time.perf_counter() - start > budget_s:
                break   # big batches of slow models: enough samples
        t = np.array(times)
        rows.append({"batch": b, "median_ms": float(np.median(t) * 1e3), "p95_ms": float(np.percentile(t, 95) * 1e3),
                     "runs": len(t), "per_flow_us": float(np.median(t) / b * 1e6)})
    return rows


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ae-ids", default="../ae-ids-cicids2017", help="root of the ae-ids-cicids2017 repo")
    ap.add_argument("--data"), ap.add_argument("--models"), ap.add_argument("--results")
    ap.add_argument("--detectors", default="ae,if,rf,zmax,tree")
    ap.add_argument("--max-batch", type=int, default=4096)
    ap.add_argument("--repeats", type=int, default=50)
    ap.add_argument("--budget", type=float, default=3.0, help="max seconds spent per batch size")
    ap.add_argument("--threads", type=int, default=1,
                    help="CPU threads per detector call (1 = one core, the realistic case for a sensor)")
    ap.add_argument("--out", default="results")
    args = ap.parse_args(argv)

    set_threads(args.threads)
    art = Artifacts.from_args(args.ae_ids, args.data, args.models, args.results)
    dets = load_detectors(art, wanted=args.detectors.split(","))
    df, feats = load_flows(art)
    X = df[feats].to_numpy()
    sizes = [2 ** k for k in range(0, 13) if 2 ** k <= args.max_batch]
    rng = np.random.default_rng(0)

    rows = []
    for name, det in dets.items():
        det.score(X[:64])  # warm up (first torch call is slow)
        print(f"[{name}] timing batch sizes {sizes[0]}..{sizes[-1]}", flush=True)
        for r in time_batches(det.score, X, sizes, args.repeats, args.budget, rng):
            rows.append({"detector": name, **r})
            print(f"   batch {r['batch']:5d}: {r['median_ms']:9.3f} ms  ({r['per_flow_us']:8.2f} us/flow)", flush=True)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(out / "service_times.csv", index=False)
    (out / "machine.json").write_text(json.dumps({
        "platform": platform.platform(), "processor": platform.processor(), "python": platform.python_version(),
        "cpu_count": os.cpu_count(), "threads": args.threads,
    }, indent=2))
    print(f"\nwrote {out / 'service_times.csv'}  ->  next: rtids-score")


if __name__ == "__main__":
    main()
