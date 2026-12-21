#!/usr/bin/env python3
"""Statistical comparison of the scalers from an experiment folder.

    python scripts/analyze_stats.py --root results/exp3_calibrated
    python scripts/analyze_stats.py --root results/exp3_calibrated --exclude-flagged

For every load and metric:
  * Kruskal-Wallis test across the scalers;
  * pairwise two-sided Mann-Whitney U tests, Holm-corrected over all pairwise tests of that metric
    (3 pairs x number of loads), because three scalers x several loads is a multiple-testing setting;
  * Vargha-Delaney A12 effect size (0.5 = no effect; >0.5 means the first scaler has larger values);
  * bootstrap 95% CI of the difference in medians.
Pooled latency percentiles get a cluster-bootstrap CI that resamples whole RUNS (requests inside a
run are not independent). Runs whose CPU-time per request is >1.5x (or <1/1.5) the median of the same
load are flagged as suspect host contention; they are kept unless --exclude-flagged is given.

Needs >= 3 runs per group (>= 10 recommended). Writes stats_tests.csv, pooled_latency.csv,
run_table.csv and stats_table.tex into the root.
"""
import argparse
import itertools
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

SCALERS = ["cpu-hpa", "hpa-inflight", "keda", "keda-cpu"]
LABEL = {"cpu-hpa": "HPA (CPU)", "hpa-inflight": "HPA (in-flight)", "keda": "KEDA", "keda-cpu": "KEDA (CPU)", "static": "static"}
METRICS = ["p95_ms", "p99_ms", "slo_violation_rate", "failure_rate", "replica_minutes",
           "scale_response_mean_s", "time_to_peak_s", "scale_down_s", "peak_replicas",
           "cpu_ms_per_request", "throughput_rps"]
RNG = np.random.default_rng(12345)


def a12(x, y):
    """Vargha-Delaney A12: P(X > Y) + 0.5 P(X == Y)."""
    x, y = np.asarray(x), np.asarray(y)
    gt = (x[:, None] > y[None, :]).sum()
    eq = (x[:, None] == y[None, :]).sum()
    return (gt + 0.5 * eq) / (len(x) * len(y))


def boot_median_diff(x, y, n=10000):
    x, y = np.asarray(x), np.asarray(y)
    d = [np.median(RNG.choice(x, len(x))) - np.median(RNG.choice(y, len(y))) for _ in range(n)]
    return float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5))


def holm(pvals):
    """Holm-Bonferroni adjusted p-values."""
    p = np.asarray(pvals, float)
    order = np.argsort(p)
    adj = np.empty_like(p)
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, (len(p) - rank) * p[i])
        adj[i] = min(1.0, running)
    return adj


def load_runs(root):
    rows = []
    for s_dir in sorted(root.iterdir()):
        if not s_dir.is_dir() or s_dir.name not in LABEL:
            continue
        for l_dir in sorted(p for p in s_dir.iterdir() if p.is_dir()):
            for r_dir in sorted(l_dir.glob("run*")):
                f = r_dir / "summary.json"
                if f.exists():
                    d = json.loads(f.read_text())
                    d.update(scaler=s_dir.name, load=l_dir.name, run=int(r_dir.name[3:]), path=str(r_dir))
                    rows.append(d)
    return pd.DataFrame(rows)


def flag_contention(df, factor=1.5):
    df = df.copy()
    df["flagged"] = False
    if "cpu_ms_per_request" not in df:
        return df
    for load, g in df.groupby("load"):
        med = g.cpu_ms_per_request.median()
        bad = (g.cpu_ms_per_request > factor * med) | (g.cpu_ms_per_request < med / factor)
        df.loc[g.index, "flagged"] = bad
    return df


def pooled_latency(df, n_boot=2000):
    out = []
    for (scaler, load), g in df.groupby(["scaler", "load"]):
        per_run = [pd.read_csv(Path(p) / "requests.csv", usecols=["latency_ms"]).latency_ms.values for p in g.path]
        row = {"scaler": scaler, "load": load, "runs": len(per_run)}
        for q in (50, 95, 99):
            row[f"p{q}_ms"] = float(np.percentile(np.concatenate(per_run), q))
        boots = {q: [] for q in (50, 95, 99)}
        for _ in range(n_boot):
            pick = RNG.integers(0, len(per_run), len(per_run))
            pooled = np.concatenate([per_run[i] for i in pick])
            for q in boots:
                boots[q].append(np.percentile(pooled, q))
        for q in boots:
            row[f"p{q}_ci_low"], row[f"p{q}_ci_high"] = np.percentile(boots[q], [2.5, 97.5])
        out.append(row)
    return pd.DataFrame(out)


def run_tests(df):
    rows = []
    for metric in METRICS:
        if metric not in df:
            continue
        metric_rows = []
        for load, g in df.groupby("load"):
            groups = {s: pd.to_numeric(g[g.scaler == s][metric], errors="coerce").dropna().values
                      for s in SCALERS if s in set(g.scaler)}
            groups = {s: v for s, v in groups.items() if len(v) >= 3}
            kw_p = np.nan
            if len(groups) >= 2 and len(set(np.concatenate(list(groups.values())))) > 1:
                kw_p = stats.kruskal(*groups.values()).pvalue
            for a, b in itertools.combinations(groups, 2):
                x, y = groups[a], groups[b]
                if len(set(np.concatenate([x, y]))) < 2:
                    p = 1.0
                else:
                    p = stats.mannwhitneyu(x, y, alternative="two-sided").pvalue
                lo, hi = boot_median_diff(x, y)
                metric_rows.append({"metric": metric, "load": load, "A": a, "B": b, "n_A": len(x), "n_B": len(y),
                                    "median_A": np.median(x), "median_B": np.median(y),
                                    "median_diff_A_minus_B": np.median(x) - np.median(y),
                                    "diff_ci_low": lo, "diff_ci_high": hi, "A12_A_gt_B": a12(x, y),
                                    "p_mannwhitney": p, "p_kruskal_load": kw_p})
        if metric_rows:
            adj = holm([r["p_mannwhitney"] for r in metric_rows])
            for r, p in zip(metric_rows, adj):
                r["p_holm"] = p
            rows += metric_rows
    return pd.DataFrame(rows)


def latex_table(tests, metrics=("p95_ms", "slo_violation_rate", "replica_minutes")):
    lines = [r"\begin{tabular}{@{}llllrrr@{}}", r"\toprule",
             r"Metric & Load & A vs B & median A / B & $A_{12}$ & $p$ (Holm) & 95\% CI of diff \\", r"\midrule"]
    for _, r in tests[tests.metric.isin(metrics)].iterrows():
        lines.append(f"{r.metric.replace('_', ' ')} & {r.load} & {LABEL[r.A]} vs {LABEL[r.B]} & "
                     f"{r.median_A:.3g} / {r.median_B:.3g} & {r.A12_A_gt_B:.2f} & {r.p_holm:.3f} & "
                     f"[{r.diff_ci_low:.3g}, {r.diff_ci_high:.3g}] \\\\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--exclude-flagged", action="store_true")
    args = ap.parse_args()
    root = Path(args.root)
    df = flag_contention(load_runs(root))
    if df.empty:
        raise SystemExit(f"no completed runs under {root}")
    counts = df.groupby(["scaler", "load"]).size().unstack(fill_value=0)
    print("runs per cell:\n", counts.to_string())
    if (counts < 10).any().any():
        print("\nNOTE: some cells have fewer than 10 runs; tests need >= 3 and are underpowered below ~10.")
    flagged = df[df.flagged]
    if len(flagged):
        print(f"\n{len(flagged)} run(s) flagged for abnormal CPU-time per request (host contention suspected):")
        print(flagged[["scaler", "load", "run", "cpu_ms_per_request"]].round(1).to_string(index=False))
    if args.exclude_flagged:
        df = df[~df.flagged]
    df.drop(columns=["path"]).to_csv(root / "run_table.csv", index=False)
    pooled = pooled_latency(df)
    pooled.to_csv(root / "pooled_latency.csv", index=False)
    tests = run_tests(df)
    tests.to_csv(root / "stats_tests.csv", index=False)
    (root / "stats_table.tex").write_text(latex_table(tests))
    pd.set_option("display.width", 220)
    print("\nPooled latency (cluster-bootstrap 95% CI over runs):")
    print(pooled.round(0).to_string(index=False))
    sig = tests[tests.p_holm < 0.05]
    print(f"\n{len(tests)} pairwise tests, {len(sig)} significant after Holm correction (alpha 0.05):")
    if len(sig):
        print(sig[["metric", "load", "A", "B", "median_A", "median_B", "A12_A_gt_B", "p_holm"]].round(3).to_string(index=False))
    print(f"\nWrote run_table.csv, pooled_latency.csv, stats_tests.csv, stats_table.tex in {root}")


if __name__ == "__main__":
    main()
