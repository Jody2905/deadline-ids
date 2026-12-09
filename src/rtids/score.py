"""rtids-score: work out, once, what every detector says about every test flow.

The simulator then only has to decide *which* detector judged a flow and *when*;
the verdict itself comes from this table. Saves results/verdicts.parquet with
family, is_attack and a flag_<detector> column per detector.

    rtids-score --ae-ids ../ae-ids-cicids2017
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .bench import set_threads
from .models import Artifacts, load_detectors, load_flows


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ae-ids", default="../ae-ids-cicids2017")
    ap.add_argument("--data"), ap.add_argument("--models"), ap.add_argument("--results")
    ap.add_argument("--detectors", default="ae,if,rf,zmax,tree")
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--out", default="results")
    args = ap.parse_args(argv)

    set_threads(args.threads)
    art = Artifacts.from_args(args.ae_ids, args.data, args.models, args.results)
    dets = load_detectors(art, wanted=args.detectors.split(","))
    df, feats = load_flows(art)
    X = df[feats].to_numpy()

    out_df = df[["family", "is_attack"]].copy()
    out_df["family"] = out_df["family"].astype(str)
    summary = {}
    for name, det in dets.items():
        flags = np.concatenate([det.flag(X[i:i + 65536]) for i in range(0, len(X), 65536)])
        out_df[f"flag_{name}"] = flags
        atk = out_df["is_attack"] == 1
        summary[name] = {
            "threshold": det.threshold,
            "recall": float(flags[atk].mean()) if atk.any() else None,
            "fpr": float(flags[~atk].mean()),
            "recall_by_family": {f: float(g[f"flag_{name}"].mean()) for f, g in out_df[atk].groupby("family")},
        }
        print(f"[{name}] recall {summary[name]['recall']:.1%}   false-positive rate {summary[name]['fpr']:.2%}")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    out_df.to_parquet(out / "verdicts.parquet", index=False)
    (out / "verdicts_summary.json").write_text(json.dumps(summary, indent=2))
    print(f"\nwrote {out / 'verdicts.parquet'} ({len(out_df):,} flows)  ->  next: rtids-run")


if __name__ == "__main__":
    main()
