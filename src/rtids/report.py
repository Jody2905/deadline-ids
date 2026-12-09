"""rtids-report: figures and a results summary from the experiment outputs.

Writes results/figures/*.png and results/summary.md, and refreshes the Results
section of README.md (between the <!-- results:start --> and <!-- results:end --> markers).

    rtids-report
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from .sim import ServiceModel  # noqa: E402

COLORS = {"fifo": "#9aa3b2", "batch:256:5": "#d08c3f", "deadline": "#3d6fb6", "deadline+tree": "#2a9d6f",
          "deadline+zmax": "#c4607a", "deadline+fallback": "#2a9d6f",
          "ae": "#3d6fb6", "rf": "#d08c3f", "if": "#8a5cb8", "zmax": "#c4607a", "tree": "#2a9d6f"}
LABELS = {"fifo": "One flow at a time", "batch:256:5": "Fixed batches (256 flows / 5 ms)",
          "deadline": "Deadline-aware batching", "deadline+tree": "Deadline-aware + tree fallback",
          "deadline+zmax": "Deadline-aware + zmax fallback", "deadline+fallback": "Deadline-aware + fallback",
          "ae": "Autoencoder", "rf": "Random Forest", "if": "Isolation Forest", "zmax": "zmax fallback",
          "tree": "Tiny tree fallback"}


def _style(ax, title, xlabel, ylabel):
    ax.set_title(title, fontsize=11, loc="left")
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.grid(alpha=0.25)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)


def fig_service(table, out):
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    for d, g in table.groupby("detector"):
        axes[0].plot(g["batch"], g["median_ms"], "o-", ms=3, color=COLORS.get(d), label=LABELS.get(d, d))
        axes[1].plot(g["batch"], g["per_flow_us"], "o-", ms=3, color=COLORS.get(d), label=LABELS.get(d, d))
    for ax in axes:
        ax.set_xscale("log", base=2)
        ax.set_yscale("log")
    _style(axes[0], "Time to judge one batch", "batch size (flows)", "milliseconds (median)")
    _style(axes[1], "Cost per flow", "batch size (flows)", "microseconds per flow")
    axes[1].legend(frameon=False, fontsize=9)
    fig.tight_layout()
    fig.savefig(out / "service_times.png", dpi=150)
    plt.close(fig)


def fig_load(steady, out, detector="ae", deadline=50):
    s = steady[(steady["detector"] == detector) & (steady["deadline_ms"] == deadline)]
    if s.empty:
        return
    g = s.groupby(["policy", "load"])[["miss_rate", "ontime_recall"]].mean().reset_index()
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    for p, gp in g.groupby("policy"):
        axes[0].plot(gp["load"], gp["miss_rate"] * 100, "o-", ms=4, color=COLORS.get(p), label=LABELS.get(p, p))
        axes[1].plot(gp["load"], gp["ontime_recall"] * 100, "o-", ms=4, color=COLORS.get(p), label=LABELS.get(p, p))
    for ax in axes:
        ax.axvline(1.0, color="#999", lw=1, ls=":")
    _style(axes[0], f"Verdicts that missed the {deadline} ms deadline", "load (1.0 = most it can handle within the deadline)", "% of flows")
    _style(axes[1], "Attacks caught on time", "load (1.0 = most it can handle within the deadline)", "% of attack flows")
    axes[0].legend(frameon=False, fontsize=9)
    fig.tight_layout()
    fig.savefig(out / f"load_{detector}.png", dpi=150)
    plt.close(fig)


def fig_deadlines(steady, out, detector="ae"):
    s = steady[(steady["detector"] == detector) & (steady["policy"] == "deadline")]
    if s["deadline_ms"].nunique() < 2:
        return
    g = s.groupby(["deadline_ms", "load"])["miss_rate"].mean().reset_index()
    fig, ax = plt.subplots(figsize=(6, 4))
    for D, gd in g.groupby("deadline_ms"):
        ax.plot(gd["load"], gd["miss_rate"] * 100, "o-", ms=4, label=f"{D} ms deadline")
    _style(ax, "Deadline-aware batching: tighter deadlines miss sooner", "load", "% of flows missing the deadline")
    ax.legend(frameon=False)
    fig.tight_layout()
    fig.savefig(out / "deadlines.png", dpi=150)
    plt.close(fig)


def fig_flood(flood, timeline, out):
    if flood is None or flood.empty:
        return
    st = flood[flood["subset"] == "stealth_in_burst"].groupby(["policy", "multiplier"])["ontime_recall"].mean().reset_index()
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    for p, gp in st.groupby("policy"):
        axes[0].plot(gp["multiplier"], gp["ontime_recall"] * 100, "o-", ms=4, color=COLORS.get(p), label=LABELS.get(p, p))
    _style(axes[0], "Quiet attacks caught on time during a flood", "flood size (x background traffic)", "% of quiet attacks")
    axes[0].legend(frameon=False, fontsize=9)
    if timeline is not None and not timeline.empty:
        for p, gp in timeline.groupby("policy"):
            axes[1].plot(gp["time_s"], gp["miss_rate"] * 100, color=COLORS.get(p), label=LABELS.get(p, p), lw=1.5)
        axes[1].axvspan(3, 7, color="#d08c3f", alpha=0.08)
        axes[1].text(5, 102, "flood", ha="center", fontsize=9, color="#8a5a1f")
        _style(axes[1], "Missed deadlines over time (largest flood)", "time (s)", "% of flows missing the deadline")
        axes[1].set_ylim(-3, 108)
    fig.tight_layout()
    fig.savefig(out / "flood.png", dpi=150)
    plt.close(fig)


def fig_live(live, out):
    if live is None or live.empty:
        return
    p = live.pivot_table(index=["policy", "load"], columns="mode", values=["miss_rate", "p99_ms"]).reset_index()
    modes = [m for m in ("simulated", "calibrated") if ("miss_rate", m) in p.columns]
    fig, axes = plt.subplots(1, len(modes), figsize=(5.5 * len(modes), 4), squeeze=False)
    titles = {"simulated": "Simulator with benchmark costs", "calibrated": "Simulator with calibrated costs"}
    for ax, m in zip(axes[0], modes):
        for pol, g in p.groupby("policy"):
            ax.scatter(g[("miss_rate", m)] * 100, g[("miss_rate", "live")] * 100, color=COLORS.get(pol),
                       label=LABELS.get(pol, pol), s=36)
        ax.plot([0, 100], [0, 100], color="#999", lw=1, ls=":")
        _style(ax, titles[m], "predicted deadline misses (%)", "measured live (%)")
    axes[0][0].legend(frameon=False, fontsize=9)
    fig.tight_layout()
    fig.savefig(out / "live_validation.png", dpi=150)
    plt.close(fig)


def pct(x):
    return "n/a" if pd.isna(x) else f"{x * 100:.1f}%"


def summary_md(res: Path, table, steady, flood, live, verdict_summary) -> str:
    info = json.loads((res / "run_info.json").read_text()) if (res / "run_info.json").exists() else {}
    bmax = info.get("bmax", 4096)
    lines = ["## Throughput: what batching buys", "",
             "| Detector | One flow at a time | Best with batching | Speed-up | Within a 50 ms deadline | Recall | False positives |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for d, g in table.groupby("detector"):
        m = ServiceModel(g["batch"], g["median_ms"])
        one, best, feas = 1 / m.cost(1), m.capacity(bmax), m.capacity(bmax, max_cost=0.025)
        vs = verdict_summary.get(d, {})
        lines.append(f"| {LABELS.get(d, d)} | {one:,.0f} flows/s | {best:,.0f} flows/s | {best / one:,.0f}x | "
                     f"{feas:,.0f} flows/s | {pct(vs.get('recall'))} | {pct(vs.get('fpr'))} |")

    if steady is not None and not steady.empty:
        lines += ["", "## Steady load, 50 ms deadline", "",
                  "Share of flows that missed the deadline / attacks caught on time. Load is relative to the most "
                  "each detector can handle while still meeting the deadline (batches no longer than 25 ms).", "",
                  "| Detector | Policy | 50% load | 100% load | 200% load |", "|---|---|---|---|---|"]
        s = steady[steady["deadline_ms"] == 50].groupby(["detector", "policy", "load"])[["miss_rate", "ontime_recall"]].mean()
        for (d, p), g in s.groupby(level=[0, 1]):
            cells = []
            for lf in (0.5, 1.0, 2.0):
                try:
                    r = g.loc[(d, p, lf)]
                    cells.append(f"{pct(r['miss_rate'])} / {pct(r['ontime_recall'])}")
                except KeyError:
                    cells.append("-")
            lines.append(f"| {LABELS.get(d, d)} | {LABELS.get(p, p)} | " + " | ".join(cells) + " |")

    if flood is not None and not flood.empty:
        st = flood[flood["subset"] == "stealth_in_burst"].groupby(["policy", "multiplier"])["ontime_recall"].mean().unstack()
        lines += ["", "## Smoke-screen flood: quiet attacks caught on time while the flood is running", "",
                  "| Policy | " + " | ".join(f"{m}x flood" for m in st.columns) + " |",
                  "|---|" + "---:|" * len(st.columns)]
        for p, r in st.iterrows():
            lines.append(f"| {LABELS.get(p, p)} | " + " | ".join(pct(x) for x in r) + " |")

    if live is not None and not live.empty:
        cal = json.loads((res / "live_calibration.json").read_text()) if (res / "live_calibration.json").exists() else {}
        lines += ["", "## Simulator vs real run (autoencoder, 50 ms deadline)", ""]
        if cal:
            ratios = ", ".join(f"{b}: {r:.2f}x" for b, r in cal["ratio_by_batch_size"].items())
            lines += [f"Inside the real-time loop a batch cost **{cal['min_ratio']:.2f}x to {cal['max_ratio']:.2f}x** "
                      f"its benchmark time (median {cal['median_ratio']:.2f}x; by batch size: {ratios}). "
                      f"The most the autoencoder can handle within the deadline is "
                      f"{cal['capacity_benchmark']:,.0f} flows/s by the benchmark and "
                      f"{cal['capacity_calibrated']:,.0f} flows/s once calibrated. "
                      "Loads below are relative to the calibrated figure.", ""]
        lines += ["| Policy | Load | Missed (live) | Predicted (calibrated) | Predicted (benchmark) | p99 live | p99 calibrated |",
                  "|---|---:|---:|---:|---:|---:|---:|"]
        p = live.pivot_table(index=["policy", "load"], columns="mode", values=["miss_rate", "p99_ms"])
        for (pol, lf), r in p.iterrows():
            get = lambda col, m: r[(col, m)] if (col, m) in r.index else np.nan
            lines.append(f"| {LABELS.get(pol, pol)} | {lf:.0%} | {pct(get('miss_rate', 'live'))} | "
                         f"{pct(get('miss_rate', 'calibrated'))} | {pct(get('miss_rate', 'simulated'))} | "
                         f"{get('p99_ms', 'live'):.2f} ms | {get('p99_ms', 'calibrated'):.2f} ms |")

    machine = json.loads((res / "machine.json").read_text()) if (res / "machine.json").exists() else {}
    if machine:
        lines += ["", f"Measured on: {machine.get('platform')}, {machine.get('cpu_count')} CPUs, "
                      f"{machine.get('threads')} thread(s) per detector call."]
    return "\n".join(lines) + "\n"


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results", default="results")
    ap.add_argument("--readme", default="README.md", help="README to update ('' to skip)")
    args = ap.parse_args(argv)
    res = Path(args.results)
    figs = res / "figures"
    figs.mkdir(parents=True, exist_ok=True)

    read = lambda name: pd.read_csv(res / name) if (res / name).exists() else None
    table, steady, flood, timeline, live = (read(n) for n in
        ("service_times.csv", "steady.csv", "flood.csv", "flood_timeline.csv", "live_validation.csv"))
    vsum = json.loads((res / "verdicts_summary.json").read_text()) if (res / "verdicts_summary.json").exists() else {}

    fig_service(table, figs)
    if steady is not None:
        for d in steady["detector"].unique():
            fig_load(steady, figs, d)
        fig_deadlines(steady, figs)
    fig_flood(flood, timeline, figs)
    fig_live(live, figs)

    md = summary_md(res, table, steady, flood, live, vsum)
    (res / "summary.md").write_text("# Results\n\n" + md)
    print(f"wrote {res / 'summary.md'} and figures in {figs}")

    readme = Path(args.readme) if args.readme else None
    if readme and readme.exists():
        text = readme.read_text(encoding="utf-8")
        rel = figs.as_posix()
        block = (f"<!-- results:start -->\n_Generated by `rtids-report`._\n\n"
                 f"![Deadline misses and on-time detection vs load]({rel}/load_ae.png)\n\n"
                 f"![Quiet attacks during a flood]({rel}/flood.png)\n\n"
                 + md.replace("## ", "### ") + "\n<!-- results:end -->")
        new = re.sub(r"<!-- results:start -->.*?<!-- results:end -->", lambda _: block, text, flags=re.S)
        readme.write_text(new, encoding="utf-8")
        print(f"updated the Results section of {readme}")


if __name__ == "__main__":
    main()
