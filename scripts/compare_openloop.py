#!/usr/bin/env python3
"""Compare open-loop runs (fixed request rate) with the closed-loop runs, for the amplitudes both have.

    python scripts/compare_openloop.py

Question answered: does KEDA still stop at about 3 replicas when requests keep arriving at a fixed rate?
For every amplitude and scaler it reports, for the closed-loop and the open-loop runs, the peak replicas, the
undershoot against the policy-implied replicas, the first scale-up decision after the first spike, the share of
requests above the SLO or failed, replica-minutes, and the request rate that reached each pod in the second spike
(requests started per second divided by Ready pods), plus Mann-Whitney tests (closed vs open, Holm-corrected).
Writes results/openloop_analysis/*.csv and fig_openloop.png.
"""
import json
import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "results"
SLO_MS = 500


def collect(root, arm):
    rows = []
    for rd in sorted(Path(root).glob("*/bursty/run*")):
        if not (rd / "summary.json").exists():
            continue
        s = json.loads((rd / "summary.json").read_text()); m = json.loads((rd / "meta.json").read_text())
        users, target = m["bursty"]["spike"], m["targets"]["request_rate_target"]
        need = math.ceil(round(users / target, 6)); amp = m["multiples_of_C"]["bursty_spike"]
        req = pd.read_csv(rd / "requests.csv", usecols=["timestamp", "latency_ms", "success"]); t0 = req.timestamp.min(); req["t"] = req.timestamp - t0
        ts = pd.read_csv(rd / "timeseries.csv"); ts["t"] = ts.epoch - t0
        lo, hi = 540, 660                                   # second spike, 60 to 180 s after onset
        pods = ts[(ts.t >= lo) & (ts.t < hi)].pods_ready.median()
        started = ((req.t >= lo) & (req.t < hi)).sum() / (hi - lo)
        done_ok = (((req.t + req.latency_ms / 1000) >= lo) & ((req.t + req.latency_ms / 1000) < hi) & (req.success == 1)).sum() / (hi - lo)
        stats_f = rd / "openloop_stats.json"; g = json.loads(stats_f.read_text()) if stats_f.exists() else {}
        rows.append({"arm": arm, "amplitude_C": amp, "scaler": rd.parts[-3], "run": int(rd.name[3:]), "replicas_policy": need,
                     "peak_replicas": s["peak_replicas"], "undershoot": max(0, need - s["peak_replicas"]),
                     "decision1": s["scale_response_s_per_step"][0], "slo_violation_rate": s["slo_violation_rate"],
                     "failed_share": s["failures"] / max(s["requests"], 1), "replica_minutes": s["replica_minutes"],
                     "ready_pods_spike2": pods, "started_per_pod": started / pods if pods else np.nan,
                     "completed_per_pod": done_ok / pods if pods else np.nan,
                     "gen_dropped": g.get("dropped"), "gen_lag_p99_ms": g.get("lag_ms_p99")})
    return rows


def holm(p):
    p = np.asarray(p, float); o = np.argsort(p); adj = np.empty_like(p); run = 0
    for k, i in enumerate(o):
        run = max(run, (len(p) - k) * p[i]); adj[i] = min(1, run)
    return adj


def main():
    rows = []
    for d in sorted(R.glob("exp4_amp[46]C")):
        rows += collect(d, "closed-loop")
    for d in sorted(R.glob("exp5_openloop_amp[46]C")):
        rows += collect(d, "open-loop")
    df = pd.DataFrame(rows)
    if df.empty or (df.arm == "open-loop").sum() == 0:
        raise SystemExit("no finished open-loop runs found in results/exp5_openloop_amp4C and 6C")
    out = R / "openloop_analysis"; out.mkdir(exist_ok=True); df.to_csv(out / "per_run_openloop.csv", index=False)
    pd.set_option("display.width", 220)
    summ = df.groupby(["amplitude_C", "scaler", "arm"]).agg(n=("run", "size"), policy_replicas=("replicas_policy", "first"), peak_median=("peak_replicas", "median"),
            undershoot_median=("undershoot", "median"), first_decision_s=("decision1", "median"), slo_or_failed_median=("slo_violation_rate", "median"),
            failed_share_median=("failed_share", "median"), replica_min_median=("replica_minutes", "median"), ready_pods_spike2=("ready_pods_spike2", "median"),
            started_per_pod=("started_per_pod", "median"), completed_per_pod=("completed_per_pod", "median")).round(2)
    summ.to_csv(out / "openloop_summary.csv"); print(summ.to_string())
    tests = []
    for (amp, sc), g in df.groupby(["amplitude_C", "scaler"]):
        for m in ("peak_replicas", "undershoot", "slo_violation_rate", "replica_minutes", "started_per_pod"):
            a = g[g.arm == "closed-loop"][m].dropna().values; b = g[g.arm == "open-loop"][m].dropna().values
            if len(a) >= 3 and len(b) >= 3:
                p = 1.0 if len(set(np.concatenate([a, b]))) < 2 else stats.mannwhitneyu(a, b, alternative="two-sided").pvalue
                tests.append({"amplitude_C": amp, "scaler": sc, "metric": m, "median_closed": np.median(a), "median_open": np.median(b), "n_closed": len(a), "n_open": len(b), "p": p})
    T = pd.DataFrame(tests)
    if len(T):
        T["p_holm"] = holm(T.p.values); T.to_csv(out / "openloop_tests.csv", index=False)
        print("\nclosed-loop vs open-loop (Mann-Whitney, Holm over all tests); * = p < 0.05")
        print(T.assign(sig=np.where(T.p_holm < 0.05, "*", ""))[["amplitude_C", "scaler", "metric", "median_closed", "median_open", "p_holm", "sig"]].round(3).to_string(index=False))
    fig, axes = plt.subplots(1, 2, figsize=(7.1, 2.6), sharey=True)
    colors = {("cpu-hpa", "closed-loop"): "#9ebcda", ("cpu-hpa", "open-loop"): "#4C72B0", ("keda", "closed-loop"): "#a1d99b", ("keda", "open-loop"): "#31a354"}
    for ax, amp in zip(axes, sorted(df.amplitude_C.unique())):
        for i, (sc, arm) in enumerate(colors):
            v = df[(df.amplitude_C == amp) & (df.scaler == sc) & (df.arm == arm)].peak_replicas.values
            ax.scatter(np.full(len(v), i) + np.linspace(-.12, .12, max(len(v), 1))[:len(v)], v, color=colors[(sc, arm)], s=14, zorder=3)
            if len(v): ax.hlines(np.median(v), i - .3, i + .3, color="k", lw=1.2)
        ax.axhline(df[df.amplitude_C == amp].replicas_policy.iloc[0], color="k", ls=":", lw=0.8); ax.set_title(f"{amp:g}C spikes")
        ax.set_xticks(range(4)); ax.set_xticklabels(["CPU HPA\nclosed", "CPU HPA\nopen", "KEDA\nclosed", "KEDA\nopen"], fontsize=6.5)
    axes[0].set_ylabel("peak replicas (dotted: policy-implied)")
    fig.tight_layout(); fig.savefig(out / "fig_openloop.png", dpi=170)
    print(f"\nwrote {out}/per_run_openloop.csv, openloop_summary.csv, openloop_tests.csv, fig_openloop.png")
    for amp in sorted(df.amplitude_C.unique()):
        k = df[(df.amplitude_C == amp) & (df.scaler == "keda")]
        c, o = k[k.arm == "closed-loop"].peak_replicas, k[k.arm == "open-loop"].peak_replicas
        if len(o):
            print(f"KEDA at {amp:g}C: peak replicas closed-loop median {c.median():.1f}, open-loop median {o.median():.1f} (policy-implied {int(k.replicas_policy.iloc[0])})")
    print("\nHow to read it: if KEDA's open-loop peak is clearly higher than its closed-loop peak and approaches the policy-implied number,\n"
          "the explanation (closed-loop clients flatten the request-rate signal) is supported. If the two are similar, it is not.")


if __name__ == "__main__":
    main()
