#!/usr/bin/env python3
"""Compare scalers across bursty-load amplitudes using the metrics named in the problem statement.

    python scripts/combine_amplitudes.py --roots results/exp4_amp2C results/exp4_amp4C results/exp4_amp6C \
           --scalers cpu-hpa keda --out results/amplitude_analysis

Per run: scale-up latency (spike onset -> first rise of desired replicas, mean over spikes that triggered one),
share of spikes that triggered a scale-up, replica overshoot / undershoot (peak replicas vs the replicas the spike
needs = ceil(spike requests per second / per-pod request-rate target)), SLO-violation duration (total seconds in
5-second windows whose p95 exceeds the SLO), replica-minutes. Per amplitude and metric: medians, Mann-Whitney U,
Vargha-Delaney A12, Holm correction across amplitudes. Writes CSVs and fig_amplitude.png.
"""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_stats import a12, holm  # noqa: E402

import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

SLO_MS = 500
METRICS = [("scale_up_latency_s", "scale-up latency (s)"), ("overshoot", "replica overshoot"),
           ("undershoot", "replica undershoot"), ("slo_violation_duration_s", "SLO-violation duration (s)"),
           ("replica_minutes", "replica-minutes"), ("slo_violation_rate", "SLO violations (share of requests)")]


def slo_duration_s(req_csv, window=5):
    req = pd.read_csv(req_csv, usecols=["timestamp", "latency_ms"])
    t = req.timestamp - req.timestamp.min()
    w = (t // window).astype(int)
    p95 = req.groupby(w).latency_ms.quantile(0.95)
    n = req.groupby(w).size()
    return float(((p95 > SLO_MS) & (n >= 3)).sum() * window)


def collect(roots, scalers, load):
    rows = []
    for root in map(Path, roots):
        for s in scalers:
            for rd in sorted((root / s / load).glob("run*")):
                if not (rd / "summary.json").exists():
                    continue
                d = json.loads((rd / "summary.json").read_text())
                m = json.loads((rd / "meta.json").read_text())
                spike_users = m["bursty"]["spike"]
                per_pod = m["targets"]["request_rate_target"]
                needed = math.ceil(round(spike_users / per_pod, 6))
                peak = d["peak_replicas"]
                rows.append({"root": root.name, "amplitude_C": m["multiples_of_C"]["bursty_spike"], "scaler": s,
                             "run": int(rd.name[3:]), "spike_users": spike_users, "replicas_needed": needed,
                             "peak_replicas": peak, "overshoot": max(0, peak - needed), "undershoot": max(0, needed - peak),
                             "scale_up_latency_s": d["scale_response_mean_s"],
                             "spikes_triggering_scale_up": f'{d["steps_scaled_up"]}/{d["steps_total"]}',
                             "share_spikes_scaled": d["steps_scaled_up"] / d["steps_total"],
                             "slo_violation_duration_s": slo_duration_s(rd / "requests.csv"),
                             "slo_violation_rate": d["slo_violation_rate"], "replica_minutes": d["replica_minutes"],
                             "p95_ms": d["p95_ms"], "cold_start_s": d.get("pod_startup_mean_s"),
                             "cpu_ms_per_request": d.get("cpu_ms_per_request")})
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--roots", nargs="+", required=True)
    ap.add_argument("--scalers", nargs="+", default=["cpu-hpa", "keda"])
    ap.add_argument("--load", default="bursty")
    ap.add_argument("--out", default="results/amplitude_analysis")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df = collect(a.roots, a.scalers, a.load)
    if df.empty:
        sys.exit("no completed runs found")
    df.to_csv(out / "per_run_amplitude.csv", index=False)
    pd.set_option("display.width", 220)
    print("runs per amplitude and scaler:\n", df.groupby(["amplitude_C", "scaler"]).size().unstack(fill_value=0).to_string())

    summ = df.groupby(["amplitude_C", "scaler"]).agg(
        n=("run", "size"), replicas_needed=("replicas_needed", "first"), peak_median=("peak_replicas", "median"),
        overshoot_median=("overshoot", "median"), undershoot_median=("undershoot", "median"),
        scale_up_latency_median_s=("scale_up_latency_s", "median"), share_spikes_scaled=("share_spikes_scaled", "mean"),
        slo_duration_median_s=("slo_violation_duration_s", "median"), slo_rate_median=("slo_violation_rate", "median"),
        replica_minutes_median=("replica_minutes", "median"), cold_start_median_s=("cold_start_s", "median")).round(2)
    summ.to_csv(out / "amplitude_summary.csv")
    print("\n", summ.to_string())

    A, B = a.scalers[0], a.scalers[1]
    tests = []
    for metric, _ in METRICS:
        rows = []
        for amp, g in df.groupby("amplitude_C"):
            x = pd.to_numeric(g[g.scaler == A][metric], errors="coerce").dropna().values
            y = pd.to_numeric(g[g.scaler == B][metric], errors="coerce").dropna().values
            if len(x) < 3 or len(y) < 3:
                continue
            same = len(set(np.concatenate([x, y]))) < 2
            p = 1.0 if same else stats.mannwhitneyu(x, y, alternative="two-sided").pvalue
            rows.append({"metric": metric, "amplitude_C": amp, "A": A, "B": B, "n_A": len(x), "n_B": len(y),
                         "median_A": np.median(x), "median_B": np.median(y), f"A12_{A}_gt_{B}": a12(x, y), "p": p})
        if rows:
            for r, adj in zip(rows, holm([r["p"] for r in rows])):
                r["p_holm"] = adj
            tests += rows
    t = pd.DataFrame(tests)
    t.to_csv(out / "amplitude_tests.csv", index=False)
    if len(t):
        print(f"\n{len(t)} tests; significant after Holm (alpha 0.05):", int((t.p_holm < 0.05).sum()))
        print(t[t.p_holm < 0.05][["metric", "amplitude_C", "median_A", "median_B", "p_holm"]].round(3).to_string(index=False))

    colors = {"cpu-hpa": "#4C72B0", "keda": "#55A868", "hpa-inflight": "#DD8452"}
    amps = sorted(df.amplitude_C.unique())
    fig, axes = plt.subplots(2, 3, figsize=(11, 6))
    for ax, (metric, label) in zip(axes.flat, METRICS):
        for i, s in enumerate(a.scalers):
            for j, amp in enumerate(amps):
                v = pd.to_numeric(df[(df.scaler == s) & (df.amplitude_C == amp)][metric], errors="coerce").dropna().values
                if len(v):
                    x = j + (i - (len(a.scalers) - 1) / 2) * 0.3
                    ax.scatter(np.full(len(v), x) + np.linspace(-.05, .05, len(v)), v, color=colors.get(s), s=18, alpha=.8,
                               label=s if j == 0 else None)
                    ax.hlines(np.median(v), x - .13, x + .13, color="k", lw=1.3)
        ax.set_xticks(range(len(amps)))
        ax.set_xticklabels([f"{x:g}C" for x in amps])
        ax.set_xlabel("spike amplitude")
        ax.set_ylabel(label)
    axes[0][0].legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "fig_amplitude.png", dpi=160)
    print(f"\nwrote CSVs and fig_amplitude.png in {out}")


if __name__ == "__main__":
    main()
