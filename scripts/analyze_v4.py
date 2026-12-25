#!/usr/bin/env python3
"""Analysis of the v4 open-loop runs.

Blocks: d3 = open loop 3C (load to the NodePort), i3 = open loop 3C through the ingress (KEDA with the counter inside the pod
("keda") and in front of the pods ("keda-ingress")), d2 = open loop 2C, pilot (not analysed statistically).

PRIMARY METRICS, fixed before the runs (reviewer point 3), one test per metric and pair of scalers:
    1. decision_time_s : seconds from the start of spike 1 to the first scale-up decision; a run without any decision is
                         censored at the spike length (180 s)
    2. slow_share_pct  : share of requests that were slower than 500 ms or failed, during the two spikes (mean of both)
    3. replica_minutes : replica-minutes of the whole run
Family for the Holm correction: 3 metrics x 3 pairs = 9 tests per block (27 over the three blocks, also reported).
All other metrics are exploratory: raw p-values, no claim of significance.

    python scripts/analyze_v4.py
Writes results/v4_analysis/*.csv and a text report.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_v3 import a12, holm, run_metrics  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "results"
OUT = R / "v4_analysis"
BLOCKS = {"d3": ("exp8_v4_open_amp3C", ["cpu-hpa", "keda", "keda-cpu"]), "i3": ("exp9_v4_ingress_amp3C", ["cpu-hpa", "keda", "keda-ingress"]),
          "d2": ("exp8_v4_open_amp2C", ["cpu-hpa", "keda", "keda-cpu"])}
PRIMARY = ["decision_time_s", "slow_share_pct", "replica_minutes"]
EXPLORATORY = ["failed_share", "slo_violation_duration_s", "peak_replicas", "rmin_per_1k_ok", "cpu_ms_per_request", "needed_emp1", "under_emp"]
SPIKE_S = 180


def pairs(arms):
    return [(arms[0], arms[1]), (arms[0], arms[2]), (arms[1], arms[2])]


def signal_columns(df):
    """Fraction of the offered rate that each counter saw during the spikes (from results/v4/signals.csv)."""
    f = R / "v4" / "signals.csv"
    if not f.exists():
        return df
    sg = pd.read_csv(f)
    for c in sg.columns:
        sg[c] = pd.to_numeric(sg[c], errors="coerce")
    pod, ing = [], []
    for _, r in df.iterrows():
        rd = Path(r["dir"])
        try:
            t0 = pd.read_csv(rd / "requests.csv", usecols=["timestamp"]).timestamp.min()
            m = json.loads((rd / "meta.json").read_text())["bursty"]
        except Exception:
            pod.append(np.nan); ing.append(np.nan); continue
        sp, ig = [], []
        for k in range(int(m["spikes"])):
            on = t0 + m["lead"] + k * (m["spike_s"] + m["gap"])
            w = sg[(sg.epoch >= on + 20) & (sg.epoch < on + m["spike_s"])]
            if len(w):
                sp.append(w.pod_rate_15s.mean() / m["spike"])
                ig.append(w.ingress_rate_15s.mean() / m["spike"] if w.ingress_rate_15s.notna().any() else np.nan)
        pod.append(np.nanmean(sp) if sp else np.nan)
        ing.append(np.nanmean(ig) if ig and not all(np.isnan(ig)) else np.nan)
    df = df.copy()
    df["pod_counter_saw_frac_of_offered"], df["ingress_counter_saw_frac_of_offered"] = pod, ing
    return df


def main():
    needed = {}
    nf = R / "v4" / "needed_replicas_open.json"
    if nf.exists():
        needed = json.loads(nf.read_text()).get("amps", {})
    rows = []
    for b, (exp, arms) in BLOCKS.items():
        amp = {"d3": 3, "i3": 3, "d2": 2}[b]
        ne = needed.get(f"{amp:g}", {}).get("needed")
        ne = ne if isinstance(ne, int) else None
        for s in arms:
            for rd in sorted((R / exp / s / "bursty").glob("run*")):
                if not (rd / "summary.json").exists():
                    continue
                d = run_metrics(rd, b, ne)
                d["block"], d["dir"], d["order_in_block"] = b, str(rd), np.nan
                dec = d.get("decision1")
                d["no_decision"] = bool(pd.isna(dec))
                d["decision_time_s"] = float(dec) if not pd.isna(dec) else float(SPIKE_S)
                d["slow_share_pct"] = float(np.nanmean([d.get("slow1", np.nan), d.get("slow2", np.nan)]))
                rows.append(d)
    if not rows:
        raise SystemExit("no finished v4 runs found")
    df = pd.DataFrame(rows)
    df = signal_columns(df)
    OUT.mkdir(exist_ok=True)
    df.to_csv(OUT / "per_run_v4.csv", index=False)
    pd.set_option("display.width", 230)
    pd.set_option("display.max_columns", 50)
    lines = []

    def say(*a):
        t = " ".join(str(x) for x in a)
        print(t)
        lines.append(t)

    keep = PRIMARY + EXPLORATORY + ["no_decision", "pod_counter_saw_frac_of_offered", "ingress_counter_saw_frac_of_offered"]
    keep = [c for c in keep if c in df.columns]
    med = df.groupby(["block", "scaler"])[keep].median(numeric_only=True).round(2)
    med.insert(0, "runs", df.groupby(["block", "scaler"]).size())
    med.insert(1, "runs_without_scale_up", df.groupby(["block", "scaler"]).no_decision.sum())
    med.to_csv(OUT / "medians_v4.csv")
    say("MEDIANS PER CASE (primary metrics first)\n" + med.to_string())

    # ---- primary tests, Holm over 9 per block and over all
    tests = []
    for b, (exp, arms) in BLOCKS.items():
        g = df[df.block == b]
        if g.empty:
            continue
        for m in PRIMARY + EXPLORATORY:
            for a, c in pairs(arms):
                x = pd.to_numeric(g[g.scaler == a][m], errors="coerce").dropna().values
                y = pd.to_numeric(g[g.scaler == c][m], errors="coerce").dropna().values
                if len(x) >= 3 and len(y) >= 3:
                    p = 1.0 if len(set(np.concatenate([x, y]))) < 2 else stats.mannwhitneyu(x, y, alternative="two-sided").pvalue
                    tests.append({"block": b, "family": "primary" if m in PRIMARY else "exploratory", "metric": m, "a": a, "b": c, "n_a": len(x), "n_b": len(y),
                                  "median_a": np.median(x), "median_b": np.median(y), "A12_a_gt_b": a12(x, y), "p": p})
    T = pd.DataFrame(tests)
    if len(T):
        T["p_holm_block"] = np.nan
        T["p_holm_all_primary"] = np.nan
        for b in T.block.unique():
            idx = T[(T.block == b) & (T.family == "primary")].index
            T.loc[idx, "p_holm_block"] = holm(T.loc[idx, "p"].values)
        idx = T[T.family == "primary"].index
        T.loc[idx, "p_holm_all_primary"] = holm(T.loc[idx, "p"].values)
        T.to_csv(OUT / "tests_v4.csv", index=False)
        P = T[T.family == "primary"]
        say(f"\nPRIMARY TESTS ({len(P)} tests; Holm within a block over 9, and over all)")
        say(P[["block", "metric", "a", "b", "n_a", "n_b", "median_a", "median_b", "A12_a_gt_b", "p", "p_holm_block", "p_holm_all_primary"]].round(4).to_string(index=False))
        say(f"  significant after Holm within a block (<0.05): {int((P.p_holm_block < 0.05).sum())}; over all: {int((P.p_holm_all_primary < 0.05).sum())}")
        E = T[(T.family == "exploratory") & (T.p < 0.01)]
        say(f"\nEXPLORATORY comparisons with raw p < 0.01 (no multiplicity claim): {len(E)}")
        if len(E):
            say(E[["block", "metric", "a", "b", "median_a", "median_b", "p"]].round(4).to_string(index=False))

    # ---- order effects
    oe = []
    for (b, s), g in df.groupby(["block", "scaler"]):
        g = g.sort_values("run")
        first, rest = g[g.run == 1].failed_share.values, g[g.run > 1].failed_share.values
        rho = stats.spearmanr(g.run, g.failed_share).statistic if len(g) > 3 and g.failed_share.nunique() > 1 else np.nan
        oe.append({"block": b, "scaler": s, "failed_pct_run1": round(100 * first[0], 2) if len(first) else np.nan,
                   "failed_pct_median_runs_2plus": round(100 * np.median(rest), 2) if len(rest) else np.nan,
                   "runs_with_failures": int((g.failed_share > 0).sum()), "spearman_run_vs_failed": round(rho, 2) if not pd.isna(rho) else np.nan})
    oe = pd.DataFrame(oe)
    oe.to_csv(OUT / "order_effects_v4.csv", index=False)
    say("\nORDER EFFECTS (repetition 1 against the rest; warm-up runs were discarded)\n" + oe.to_string(index=False))
    wu = []
    for d in sorted(R.glob("warmup_v4_*/*/bursty/run1/summary.json")):
        s = json.loads(d.read_text())
        wu.append({"block": d.parts[-5].replace("warmup_v4_", ""), "scaler": d.parts[-4], "failed_pct": round(100 * s["failures"] / max(s["requests"], 1), 2), "peak_replicas": s.get("peak_replicas")})
    if wu:
        say("\nDISCARDED WARM-UP RUNS\n" + pd.DataFrame(wu).to_string(index=False))
    order_info = []
    for b, (exp, arms) in BLOCKS.items():
        f = R / exp / "order.log"
        if f.exists():
            first = [l.split(":")[1].split()[0] for l in f.read_text().splitlines() if ":" in l]
            order_info.append({"block": b, "repetitions": len(first), **{f"first_{a}": first.count(a) for a in arms}})
    if order_info:
        say("\nHOW OFTEN EACH SCALER RAN FIRST IN A REPETITION (random order check)\n" + pd.DataFrame(order_info).to_string(index=False))

    # ---- where the counter sits
    if "ingress_counter_saw_frac_of_offered" in df:
        w = df[df.block.isin(["i3", "d3"])].groupby(["block", "scaler"])[["pod_counter_saw_frac_of_offered", "ingress_counter_saw_frac_of_offered"]].median().round(2)
        say("\nSHARE OF THE OFFERED RATE THAT EACH COUNTER SAW DURING THE SPIKES (median over runs)\n" + w.to_string())
    say("\nCENSORING: runs without any scale-up decision are counted as 180 s for decision_time_s (column runs_without_scale_up above).")
    if df.gate_ratio.notna().any():
        say(f"machine-speed gate ratios before the runs: {df.gate_ratio.min():.2f} to {df.gate_ratio.max():.2f}")
    if "gen_dropped" in df:
        say(f"open-loop generator: {int(df.gen_dropped.sum())} requests dropped by the in-flight cap, schedule lag p99 at most {df.gen_lag_p99_ms.max():.1f} ms")
    (OUT / "report_v4.txt").write_text("\n".join(lines) + "\n")
    say(f"\nwrote {OUT}/per_run_v4.csv, medians_v4.csv, tests_v4.csv, order_effects_v4.csv, report_v4.txt")


if __name__ == "__main__":
    main()
