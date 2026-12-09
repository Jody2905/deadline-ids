"""Load the trained detectors from the ae-ids-cicids2017 repo and wrap each one as
`score(X_raw) -> anomaly scores`, so timing includes preprocessing, as it would in a
real deployment where every flow arrives as raw CICFlowMeter features.

Also defines two cheap fallback detectors for when the system is overloaded:

tree     one shallow decision tree (depth 6) trained on the same labelled split as the
         Random Forest, on raw features, so it needs no preprocessing at all.

zmax     the unsupervised option:

    zmax(flow) = max |z_j| over features, z = the same standardised, log-scaled values the AE sees
                 (but not clipped, so extreme flows stay distinguishable)

It needs no model at all (one vectorised max per flow), flags flows that are extreme
on any single feature, and is thresholded on benign validation flows like the others.
It is far weaker than the autoencoder on subtle attacks, but floods and scans
(the attacks that also create overload) are exactly the flows with extreme feature values.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import joblib
import numpy as np
import pandas as pd

from aeids import feature_columns
from aeids.features import Preprocessor

from . import AEIDS_LAYOUT


@dataclass
class Artifacts:
    root: Path
    data: Path
    models: Path
    results: Path

    @classmethod
    def from_args(cls, root: str, data: str | None = None, models: str | None = None,
                  results: str | None = None) -> "Artifacts":
        r = Path(root)
        return cls(
            root=r,
            data=Path(data) if data else r / AEIDS_LAYOUT["data"],
            models=Path(models) if models else r / AEIDS_LAYOUT["models"],
            results=Path(results) if results else r / AEIDS_LAYOUT["results"],
        )

    def check(self) -> None:
        missing = [p for p in (self.data, self.models / "preprocessor.joblib", self.results / "thresholds.json")
                   if not p.exists()]
        if missing:
            raise SystemExit(
                "Can't find the ae-ids outputs:\n  " + "\n  ".join(map(str, missing)) +
                "\nRun ids-prepare and ids-train in the ae-ids-cicids2017 repo first, "
                "or point --ae-ids / --data / --models / --results at them."
            )


@dataclass
class Detector:
    name: str
    score: Callable[[np.ndarray], np.ndarray]   # raw features -> anomaly score (higher = worse)
    threshold: float
    extra: dict = field(default_factory=dict)

    def flag(self, X_raw: np.ndarray) -> np.ndarray:
        return self.score(X_raw) > self.threshold


def load_flows(art: Artifacts, splits=("test",)) -> tuple[pd.DataFrame, list[str]]:
    df = pd.read_parquet(art.data)
    df = df[df["split"].isin(splits)].reset_index(drop=True)
    return df, feature_columns(df)


def load_detectors(art: Artifacts, wanted=("ae", "if", "rf", "zmax", "tree"), zmax_percentile: float = 99.0,
                   tree_depth: int = 6, tree_samples: int = 300_000) -> dict[str, Detector]:
    art.check()
    pre: Preprocessor = Preprocessor.load(art.models / "preprocessor.joblib")
    thresholds = json.loads((art.results / "thresholds.json").read_text())["thresholds"]
    dets: dict[str, Detector] = {}

    if "ae" in wanted and (art.models / "autoencoder.pt").exists():
        import torch
        from aeids.autoencoder import AutoEncoder

        ckpt = torch.load(art.models / "autoencoder.pt", map_location="cpu")
        ae = AutoEncoder(ckpt["n_features"], ckpt["hidden"])
        ae.load_state_dict(ckpt["state_dict"])
        ae.eval()

        @torch.inference_mode()
        def score_ae(X_raw: np.ndarray) -> np.ndarray:
            x = torch.from_numpy(pre.transform(X_raw))
            return ((ae(x) - x) ** 2).mean(dim=1).numpy()

        dets["ae"] = Detector("ae", score_ae, thresholds["ae"])

    if "if" in wanted and (art.models / "isolation_forest.joblib").exists():
        iso = joblib.load(art.models / "isolation_forest.joblib")
        iso.set_params(n_jobs=1)
        dets["if"] = Detector("if", lambda X: -iso.score_samples(pre.transform(X)), thresholds["if"])

    if "rf" in wanted and (art.models / "random_forest.joblib").exists():
        rf = joblib.load(art.models / "random_forest.joblib")
        rf.set_params(n_jobs=1)
        dets["rf"] = Detector("rf", lambda X: rf.predict_proba(pre.transform(X))[:, 1], thresholds.get("rf", 0.5))

    if "zmax" in wanted:
        # Same log-scaling and standardising as the AE sees, but *without* the +/-10 clip:
        # with the clip, benign validation flows already reach 10, so the threshold sits on
        # the ceiling and no flow can ever exceed it.
        from aeids.features import signed_log

        keep, mean, std = pre.keep_, pre.mean_, pre.std_

        def score_zmax(X_raw: np.ndarray) -> np.ndarray:
            Z = (signed_log(X_raw[:, keep].astype(np.float64)) - mean) / std
            return np.abs(Z).max(axis=1)

        val, feats = load_flows(art, splits=("val_benign",))
        thr = float(np.percentile(score_zmax(val[feats].to_numpy()), zmax_percentile))
        dets["zmax"] = Detector("zmax", score_zmax, thr, {"percentile": zmax_percentile})

    if "tree" in wanted:
        # Cheap *and* informed fallback: one shallow decision tree trained on the same labelled
        # split as the Random Forest, on raw features (trees don't need log-scaling), so it skips
        # preprocessing entirely. Fitted here in a few seconds with a fixed seed.
        from sklearn.tree import DecisionTreeClassifier

        sup, feats = load_flows(art, splits=("sup_train",))
        if len(sup):
            if len(sup) > tree_samples:
                sup = sup.sample(tree_samples, random_state=0)
            Xs = np.nan_to_num(sup[feats].to_numpy(np.float32), nan=0.0, posinf=1e12, neginf=-1e12)
            tree = DecisionTreeClassifier(max_depth=tree_depth, random_state=0)
            tree.fit(Xs, sup["is_attack"].to_numpy())

            def score_tree(X_raw: np.ndarray) -> np.ndarray:
                X = np.nan_to_num(X_raw.astype(np.float32), nan=0.0, posinf=1e12, neginf=-1e12)
                return tree.predict_proba(X)[:, 1]

            dets["tree"] = Detector("tree", score_tree, 0.5, {"depth": tree_depth, "leaves": int(tree.get_n_leaves())})

    return dets
