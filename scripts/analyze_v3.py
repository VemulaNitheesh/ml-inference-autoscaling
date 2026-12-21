#!/usr/bin/env python3
"""Analysis of the v3 experiment (closed-loop stage exp6_v3_closed_amp*C, open-loop stage exp7_v3_open_amp*C).

    python scripts/analyze_v3.py

Per run: first scale-up decision, replicas Ready at spike onset, time until the policy-implied and the MEASURED needed
replicas (results/v3/needed_replicas.json) are Ready, peak replicas and over/undershoot against both definitions,
SLO-violation duration and rate, share of slow or failed requests per spike, replica-minutes (also per 1000 compliant
requests), CPU per request, baseline pod CPU. Per amplitude: medians, all three pairwise scaler comparisons (Mann-Whitney U,
Vargha-Delaney A12, Holm over all tests of a stage) and an equivalence check of the two targets.
Writes results/v3_analysis/*.csv and figures.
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
OUT = R / "v3_analysis"
SLO_MS = 500
REQUEST_CPU_M = 250
SCALERS = ["cpu-hpa", "keda", "keda-cpu"]
NAME = {"cpu-hpa": "CPU HPA", "keda": "KEDA (request rate)", "keda-cpu": "KEDA (CPU)"}
COLOR = {"cpu-hpa": "#4C72B0", "keda": "#55A868", "keda-cpu": "#8172B3"}
PAIRS = [("cpu-hpa", "keda"), ("cpu-hpa", "keda-cpu"), ("keda", "keda-cpu")]
STAGES = {"closed": "exp6_v3_closed_amp", "open": "exp7_v3_open_amp"}
TEST_METRICS = ["decision1", "needed_emp1", "slow1", "slow2", "slow60", "ready_onset2", "peak_replicas", "under_emp", "over_emp",
                "slo_violation_duration_s", "slo_violation_rate", "failed_share", "replica_minutes", "rmin_per_1k_ok"]


def a12(x, y):
    x, y = np.asarray(x), np.asarray(y)
    return ((x[:, None] > y[None, :]).sum() + 0.5 * (x[:, None] == y[None, :]).sum()) / (len(x) * len(y))


def holm(p):
    p = np.asarray(p, float)
    o = np.argsort(p)
    adj, run = np.empty_like(p), 0.0
    for k, i in enumerate(o):
        run = max(run, (len(p) - k) * p[i])
        adj[i] = min(1.0, run)
    return adj


def first_ready(ts, on, span, n):
    w = ts[(ts.t >= on) & (ts.t < on + span) & (ts.pods_ready >= n)]
    return float(w.t.iloc[0] - on) if len(w) else np.nan


def slo_duration(req, window=5):
    w = (req.t // window).astype(int)
    g = req.groupby(w).latency_ms
    return float(sum(window for _, v in g if len(v) >= 3 and v.quantile(0.95) > SLO_MS))


def run_metrics(rd, stage, needed_emp):
    s = json.loads((rd / "summary.json").read_text())
    m = json.loads((rd / "meta.json").read_text())
    b = m["bursty"]
    amp = m["multiples_of_C"]["bursty_spike"]
    users, rate_t = b["spike"], m["targets"]["request_rate_target"]
    policy = math.ceil(round(users / rate_t, 6))
    req = pd.read_csv(rd / "requests.csv", usecols=["timestamp", "latency_ms", "success"])
    t0 = req.timestamp.min()
    req["t"] = req.timestamp - t0
    req["bad"] = (req.latency_ms > SLO_MS) | (req.success == 0)
    ts = pd.read_csv(rd / "timeseries.csv")
    ts["t"] = ts.epoch - t0
    d = {"stage": stage, "amplitude_C": amp, "scaler": m["scaler"], "run": m["run"], "users": users, "policy_needed": policy,
         "emp_needed": needed_emp, "peak_replicas": s["peak_replicas"], "replica_minutes": s["replica_minutes"],
         "slo_violation_rate": s["slo_violation_rate"], "failed_share": s["failures"] / max(s["requests"], 1),
         "cpu_ms_per_request": s.get("cpu_ms_per_request"), "slo_violation_duration_s": slo_duration(req)}
    for k in range(int(b["spikes"])):
        on = b["lead"] + k * (b["spike_s"] + b["gap"])
        pre = ts[(ts.t >= on - 10) & (ts.t < on)]
        d[f"ready_onset{k + 1}"] = float(pre.pods_ready.max()) if len(pre) else np.nan
        steps = s.get("scale_response_s_per_step") or []
        d[f"decision{k + 1}"] = steps[k] if k < len(steps) else np.nan
        d[f"needed_pol{k + 1}"] = first_ready(ts, on, b["spike_s"], policy)
        d[f"needed_emp{k + 1}"] = first_ready(ts, on, b["spike_s"], needed_emp) if needed_emp else np.nan
        sp = req[(req.t >= on) & (req.t < on + b["spike_s"])]
        d[f"slow{k + 1}"] = 100 * sp.bad.mean() if len(sp) else np.nan
    d["slow60"] = float(np.mean([100 * req[(req.t >= b["lead"] + k * (b["spike_s"] + b["gap"])) & (req.t < b["lead"] + k * (b["spike_s"] + b["gap"]) + 60)].bad.mean()
                                 for k in range(int(b["spikes"]))]))
    pre = ts[(ts.t >= 60) & (ts.t < b["lead"])]
    d["baseline_cpu_pct"] = float((pre.cpu_m_total / pre.pods_ready.clip(lower=1) / REQUEST_CPU_M * 100).mean()) if len(pre) else np.nan
    d["rmin_per_1k_ok"] = s["replica_minutes"] / max(s["requests"] * (1 - s["slo_violation_rate"]) / 1000, 1e-9)
    if needed_emp:
        d["under_emp"], d["over_emp"] = max(0, needed_emp - s["peak_replicas"]), max(0, s["peak_replicas"] - needed_emp)
    else:
        d["under_emp"] = d["over_emp"] = np.nan
    d["under_pol"], d["over_pol"] = max(0, policy - s["peak_replicas"]), max(0, s["peak_replicas"] - policy)
    try:
        d["gate_ratio"] = json.loads((rd / "platform_gate.json").read_text())["attempts"][-1]["ratio"]
    except Exception:
        d["gate_ratio"] = np.nan
    gen = rd / "openloop_stats.json"
    if gen.exists():
        g = json.loads(gen.read_text())
        d["gen_dropped"], d["gen_lag_p99_ms"] = g.get("dropped"), g.get("lag_ms_p99")
    return d


def main():
    needed = {}
    nf = R / "v3" / "needed_replicas.json"
    if nf.exists():
        needed = json.loads(nf.read_text())["amps"]
    rows = []
    for stage, prefix in STAGES.items():
        for root in sorted(R.glob(f"{prefix}*C")):
            amp = float(root.name[len(prefix):-1])
            ne = needed.get(f"{amp:g}", {}).get("needed")
            ne = ne if isinstance(ne, int) else None
            for rd in sorted(root.glob("*/bursty/run*")):
                if (rd / "summary.json").exists():
                    rows.append(run_metrics(rd, stage, ne))
    df = pd.DataFrame(rows)
    if df.empty:
        raise SystemExit("no finished v3 runs found")
    OUT.mkdir(exist_ok=True)
    df.to_csv(OUT / "per_run_v3.csv", index=False)
    pd.set_option("display.width", 220)
    pd.set_option("display.max_columns", 40)

    cols = ["decision1", "needed_emp1", "ready_onset2", "peak_replicas", "under_emp", "over_emp", "slow1", "slow2", "slo_violation_duration_s",
            "slo_violation_rate", "failed_share", "replica_minutes", "rmin_per_1k_ok", "cpu_ms_per_request"]
    med = df.groupby(["stage", "amplitude_C", "scaler"])[cols].median().round(2)
    med.insert(0, "runs", df.groupby(["stage", "amplitude_C", "scaler"]).size())
    med.to_csv(OUT / "medians_v3.csv")
    print("MEDIANS PER CASE\n", med.to_string())

    tests = []
    for (stage, amp), g in df.groupby(["stage", "amplitude_C"]):
        for m in TEST_METRICS:
            for a, b in PAIRS:
                x = pd.to_numeric(g[g.scaler == a][m], errors="coerce").dropna().values
                y = pd.to_numeric(g[g.scaler == b][m], errors="coerce").dropna().values
                if len(x) >= 3 and len(y) >= 3:
                    p = 1.0 if len(set(np.concatenate([x, y]))) < 2 else stats.mannwhitneyu(x, y, alternative="two-sided").pvalue
                    tests.append({"stage": stage, "amplitude_C": amp, "metric": m, "a": a, "b": b, "n_a": len(x), "n_b": len(y),
                                  "median_a": np.median(x), "median_b": np.median(y), "A12_a_gt_b": a12(x, y), "p": p})
    T = pd.DataFrame(tests)
    if len(T):
        T["p_holm"] = np.nan
        for stage, idx in T.groupby("stage").groups.items():
            T.loc[idx, "p_holm"] = holm(T.loc[idx, "p"].values)
        T.to_csv(OUT / "tests_v3.csv", index=False)
        print("\nSIGNIFICANT COMPARISONS (Holm over all tests of a stage, p < 0.05)")
        sig = T[T.p_holm < 0.05]
        print(sig[["stage", "amplitude_C", "metric", "a", "b", "median_a", "median_b", "A12_a_gt_b", "p_holm"]].round(3).to_string(index=False) if len(sig) else "  none")
        print(f"  {len(sig)} of {len(T)} tests")

    tg = json.loads((R / "targets.json").read_text())
    cpu_target_m = tg["cpu_target_pct"] / 100 * REQUEST_CPU_M
    eq = df.groupby(["stage", "amplitude_C", "scaler"]).cpu_ms_per_request.median().reset_index()
    eq["cpu_equivalent_req_s"] = cpu_target_m / eq.cpu_ms_per_request
    eq["ratio_to_request_rate_target"] = eq.cpu_equivalent_req_s / tg["request_rate_target"]
    eq["pod_cpu_pct_at_rate_target"] = tg["request_rate_target"] * eq.cpu_ms_per_request / REQUEST_CPU_M * 100
    eq["cpu_target_pct"] = tg["cpu_target_pct"]
    eq.round(2).to_csv(OUT / "target_equivalence_v3.csv", index=False)
    print(f"\nTARGET EQUIVALENCE (CPU target {tg['cpu_target_pct']}% of request = {cpu_target_m:.0f} m; request-rate target {tg['request_rate_target']} req/s per pod)."
          "\n  ratio 1.0 = both scalers trigger at the same per-pod load; below 0.8 = the CPU target is effectively stricter.")
    print(eq.round(2).to_string(index=False))

    # ---------------------------------------------------------------- figures
    for stage in df.stage.unique():
        d = df[df.stage == stage]
        amps = sorted(d.amplitude_C.unique())
        fig, ax = plt.subplots(1, 4, figsize=(11, 2.8))
        d = d.assign(gap_emp=d.peak_replicas - d.emp_needed, slo_pct=100 * d.slo_violation_rate)
        for a_, (col, lab) in zip(ax, [("decision1", "first scale-up decision (s)"), ("gap_emp", "peak minus measured needed replicas"),
                                       ("slo_pct", "requests above SLO or failed (%)"), ("replica_minutes", "replica-minutes")]):
            for i, amp in enumerate(amps):
                for k, s in enumerate(SCALERS):
                    v = pd.to_numeric(d[(d.amplitude_C == amp) & (d.scaler == s)][col], errors="coerce").dropna().values
                    x = i + (k - 1) * 0.27
                    a_.scatter(np.full(len(v), x) + np.linspace(-.06, .06, max(len(v), 1))[:len(v)], v, color=COLOR[s], s=9, label=NAME[s] if i == 0 else None, zorder=3)
                    if len(v):
                        a_.hlines(np.median(v), x - .11, x + .11, color="k", lw=1.2)
            a_.set_xticks(range(len(amps)))
            a_.set_xticklabels([f"{a:g}C" for a in amps])
            a_.set_title(lab, fontsize=8)
            if col == "gap_emp":
                a_.axhline(0, color="gray", ls=":", lw=.8)
        ax[0].legend(frameon=False, fontsize=6.5)
        fig.suptitle(f"{stage}-loop experiment", fontsize=9)
        fig.tight_layout()
        fig.savefig(OUT / f"fig_v3_{stage}_metrics.png", dpi=170)
        plt.close(fig)
    cl = df[df.stage == "closed"]
    if len(cl):
        amps = sorted(cl.amplitude_C.unique())
        grid = np.arange(0, 960, 5.0)
        fig, axes = plt.subplots(1, len(amps), figsize=(3.6 * len(amps), 2.9), squeeze=False)
        for ax_, amp in zip(axes[0], amps):
            for s in SCALERS:
                rows_ = []
                for rd in sorted((R / f"{STAGES['closed']}{amp:g}C" / s / "bursty").glob("run*")):
                    if not (rd / "timeseries.csv").exists():
                        continue
                    t0 = pd.read_csv(rd / "requests.csv", usecols=["timestamp"]).timestamp.min()
                    t = pd.read_csv(rd / "timeseries.csv").dropna(subset=["hpa_current"])
                    tt, vv = (t.epoch - t0).values, t.hpa_current.values
                    idx = np.searchsorted(tt, grid, side="right") - 1
                    rows_.append(np.where(idx >= 0, vv[np.clip(idx, 0, None)], np.nan))
                if rows_:
                    M = np.array(rows_)
                    ax_.fill_between(grid, np.nanpercentile(M, 25, axis=0), np.nanpercentile(M, 75, axis=0), color=COLOR[s], alpha=.2, lw=0)
                    ax_.step(grid, np.nanmedian(M, axis=0), where="post", color=COLOR[s], label=NAME[s])
            ne = needed.get(f"{amp:g}", {}).get("needed")
            if isinstance(ne, int):
                ax_.axhline(ne, color="k", ls=":", lw=.9)
                ax_.text(935, ne + .15, f"measured need {ne}", fontsize=6, ha="right")
            ax_.set_title(f"{amp:g}C closed-loop: replicas (median, IQR)", fontsize=8)
            ax_.set_xlabel("time since load start (s)")
        axes[0][0].legend(frameon=False, fontsize=6.5, loc="upper left")
        fig.tight_layout()
        fig.savefig(OUT / "fig_v3_closed_timeline.png", dpi=170)
        plt.close(fig)
    print(f"\nwrote {OUT}/ per_run_v3.csv, medians_v3.csv, tests_v3.csv, target_equivalence_v3.csv and figures")
    if (df.gate_ratio.notna()).any():
        print(f"machine-speed gate ratios before the runs: {df.gate_ratio.min():.2f} to {df.gate_ratio.max():.2f}")
    if "gen_dropped" in df:
        o = df[df.stage == "open"]
        print(f"open-loop generator: {int(o.gen_dropped.sum())} requests dropped by the in-flight cap, schedule lag p99 at most {o.gen_lag_p99_ms.max():.1f} ms")


if __name__ == "__main__":
    main()
