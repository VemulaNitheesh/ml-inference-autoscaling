#!/usr/bin/env python3
"""Build the comparison table and paper figures from an experiment folder.

    python scripts/make_figures.py --root results/exp2_controlled
    python scripts/make_figures.py --root results/exp1_saturation

Expects <root>/<scaler>/<load>/run<N>/{summary.json,requests.csv,timeseries.csv,meta.json}.
Writes <root>/comparison.csv and <root>/figures/*.png.
"""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

LABEL = {"cpu-hpa": "HPA (CPU)", "hpa-inflight": "HPA (in-flight)", "keda": "KEDA (request rate)", "keda-cpu": "KEDA (CPU)"}
COLOR = {"cpu-hpa": "#4C72B0", "hpa-inflight": "#DD8452", "keda": "#55A868", "keda-cpu": "#8172B3"}
LOAD_ORDER = ["normal", "bursty", "heavy"]
SLO_MS = 500
METRICS = ["p50_ms", "p95_ms", "p99_ms", "slo_violation_rate", "failure_rate", "throughput_rps",
           "scale_response_mean_s", "time_to_peak_s", "scale_down_s", "replica_minutes",
           "peak_replicas", "cpu_util_pct_mean"]


def collect(root):
    data = {}
    for sdir in sorted(p for p in root.iterdir() if p.is_dir() and p.name in LABEL):
        for ldir in sorted(p for p in sdir.iterdir() if p.is_dir()):
            runs = [r for r in sorted(ldir.glob("run*")) if (r / "summary.json").exists()]
            if runs:
                data[(sdir.name, ldir.name)] = runs
    return data


def table(data):
    rows = []
    for (scaler, load), runs in data.items():
        sums = pd.DataFrame([json.loads((r / "summary.json").read_text()) for r in runs])
        lat = pd.concat([pd.read_csv(r / "requests.csv").latency_ms for r in runs])
        row = {"scaler": scaler, "load": load, "runs": len(runs)}
        for q in (50, 95, 99):
            row[f"pooled_p{q}_ms"] = float(np.percentile(lat, q))
        for m in METRICS:
            if m in sums:
                v = pd.to_numeric(sums[m], errors="coerce")
                row[f"{m}_mean"] = v.mean()
                row[f"{m}_std"] = v.std(ddof=1) if v.notna().sum() > 1 else np.nan
        rows.append(row)
    df = pd.DataFrame(rows)
    df["load"] = pd.Categorical(df["load"], [l for l in LOAD_ORDER if l in set(df["load"])], ordered=True)
    return df.sort_values(["load", "scaler"]).reset_index(drop=True)


def grouped_bars(ax, df, loads, scalers, col, err=None, scale=1.0):
    w = 0.8 / max(len(scalers), 1)
    for i, s in enumerate(scalers):
        ys, es = [], []
        for l in loads:
            r = df[(df.scaler == s) & (df.load == l)]
            ys.append(r[col].iloc[0] * scale if len(r) else np.nan)
            es.append(r[err].iloc[0] * scale if (err and len(r)) else 0)
        ax.bar(np.arange(len(loads)) + i * w - 0.4 + w / 2, ys, w, yerr=np.nan_to_num(es),
               capsize=3, label=LABEL[s], color=COLOR[s])
    ax.set_xticks(range(len(loads)))
    ax.set_xticklabels(loads)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    root = Path(ap.parse_args().root)
    data = collect(root)
    if not data:
        raise SystemExit(f"No completed runs found under {root}")
    df = table(data)
    df.to_csv(root / "comparison.csv", index=False)
    fig_dir = root / "figures"
    fig_dir.mkdir(exist_ok=True)
    scalers = [s for s in LABEL if s in set(df.scaler)]
    loads = [l for l in LOAD_ORDER if l in set(df.load)]

    # 1. latency percentiles (pooled over all runs)
    fig, axes = plt.subplots(1, len(loads), figsize=(4.2 * len(loads), 3.8), sharey=True, squeeze=False)
    for ax, load in zip(axes[0], loads):
        sub = df[df.load == load]
        w = 0.8 / len(scalers)
        for i, s in enumerate(scalers):
            r = sub[sub.scaler == s]
            if len(r):
                vals = [r[f"pooled_p{q}_ms"].iloc[0] for q in (50, 95, 99)]
                ax.bar(np.arange(3) + i * w - 0.4 + w / 2, vals, w, label=LABEL[s], color=COLOR[s])
        ax.axhline(SLO_MS, color="red", ls="--", lw=1)
        ax.set_yscale("log")
        ax.set_xticks(range(3))
        ax.set_xticklabels(["p50", "p95", "p99"])
        ax.set_title(load)
    axes[0][0].set_ylabel("latency (ms, log scale)")
    axes[0][0].text(0.02, SLO_MS * 1.1, "SLO 500 ms", color="red", fontsize=8)
    axes[0][-1].legend(fontsize=8)
    fig.suptitle("End-to-end latency, pooled over runs")
    fig.tight_layout()
    fig.savefig(fig_dir / "fig_latency.png", dpi=160)
    plt.close(fig)

    # 2. cost vs reliability
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.8))
    grouped_bars(axes[0], df, loads, scalers, "replica_minutes_mean", "replica_minutes_std")
    axes[0].set_ylabel("replica-minutes (lower = cheaper)")
    grouped_bars(axes[1], df, loads, scalers, "slo_violation_rate_mean", "slo_violation_rate_std", scale=100)
    axes[1].set_ylabel("SLO violations (% of requests)")
    axes[1].legend(fontsize=8)
    fig.suptitle("Resource cost and SLO violations (mean ± std over runs)")
    fig.tight_layout()
    fig.savefig(fig_dir / "fig_cost_slo.png", dpi=160)
    plt.close(fig)

    # 3. scaling speed
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.8))
    for ax, (col, title) in zip(axes, [("scale_response_mean_s", "scale-up response (s)"),
                                       ("time_to_peak_s", "time to peak replicas (s)"),
                                       ("scale_down_s", "scale-down delay (s)")]):
        grouped_bars(ax, df, loads, scalers, f"{col}_mean", f"{col}_std")
        ax.set_ylabel(title)
    axes[0].legend(fontsize=8)
    fig.suptitle("Scaling speed (mean ± std over runs)")
    fig.tight_layout()
    fig.savefig(fig_dir / "fig_scaling.png", dpi=160)
    plt.close(fig)

    # 4. replica timelines (run 1 of every scaler, one figure per load)
    for load in loads:
        fig, ax = plt.subplots(figsize=(8, 3.6))
        for s in scalers:
            runs = data.get((s, load))
            if not runs:
                continue
            ts = pd.read_csv(runs[0] / "timeseries.csv")
            t0 = json.loads((runs[0] / "meta.json").read_text())["locust_started_epoch"]
            ts = ts.dropna(subset=["hpa_current"])
            ax.step((ts.epoch - t0), ts.hpa_current, where="post", label=LABEL[s], color=COLOR[s])
        ax.set_xlim(left=-10)
        ax.set_xlabel("seconds since load start")
        ax.set_ylabel("replicas")
        ax.set_title(f"Replica count over time: {load} (run 1)")
        ax.legend(fontsize=8)
        fig.tight_layout()
        fig.savefig(fig_dir / f"fig_timeline_{load}.png", dpi=160)
        plt.close(fig)

    show = ["scaler", "load", "runs", "pooled_p50_ms", "pooled_p95_ms", "pooled_p99_ms",
            "slo_violation_rate_mean", "replica_minutes_mean", "scale_response_mean_s_mean"
            if "scale_response_mean_s_mean" in df else "scale_response_mean_s_mean"]
    print(df[[c for c in show if c in df]].round(2).to_string(index=False))
    print(f"\nWrote {root / 'comparison.csv'} and figures in {fig_dir}")


if __name__ == "__main__":
    main()
