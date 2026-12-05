#!/usr/bin/env python3
"""Data-quality checks for an experiment folder (reproducible version of the anomaly analysis).

    python scripts/investigate_anomalies.py --root results/exp3_calibrated

For every run it computes, from the raw files only:
  1. CPU-ms consumed per request. The same service should cost about the same CPU time per request in
     every run; a run that is ~2x higher ran on a slower or contended host, not under a different scaler.
  2. Failed requests that occur within [-6 s, +2 s] of a pod leaving the Ready set. Failures that cluster
     at pod removal point to connection draining problems (scale-in under load), not to the scaler's decision.
  3. The ratio of the server-side in-flight gauge (Prometheus, summed over pods, sampled asynchronously)
     to the client-side number of outstanding requests (exact, from the request log).
     ~1.0 = the gauge counts what clients have outstanding; <1 = backlog not yet visible to the application
     (requests queued before the handler); large single-sample excursions above the user count are sampling noise.
Writes anomalies.csv and prints runs that fail a check.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd


def analyse(run_dir):
    req = pd.read_csv(run_dir / "requests.csv")
    ts = pd.read_csv(run_dir / "timeseries.csv")
    t0 = req.timestamp.min()
    end = (req.timestamp + req.latency_ms / 1000).max()
    z = ts[(ts.epoch >= t0) & (ts.epoch <= end)]
    cpu_s = (z.cpu_m_total.iloc[:-1].values / 1000 * np.diff(z.epoch.values)).sum() if len(z) > 1 else np.nan
    # failures near pod removal
    ts = ts.assign(t=ts.epoch - t0)
    drops = ts[ts.pods_ready.diff() < 0].t.values
    fail_t = (req[req.success == 0].timestamp - t0).values
    near = int(sum(any(-6 <= t - d <= 2 for d in drops) for t in fail_t))
    # server vs client concurrency
    s = np.sort(req.timestamp.values)
    e = np.sort((req.timestamp + req.latency_ms / 1000).values)
    tt = ts.epoch.values
    m = (tt >= s.min()) & (tt <= e.max()) & ts.inflight_total.notna().values
    client = np.searchsorted(s, tt[m], side="right") - np.searchsorted(e, tt[m], side="right")
    server = ts.inflight_total.values[m]
    busy = client >= 5
    ratio = server[busy].sum() / client[busy].sum() if busy.any() else np.nan
    meta = json.loads((run_dir / "meta.json").read_text()) if (run_dir / "meta.json").exists() else {}
    return {"requests": len(req), "failures": int((req.success == 0).sum()), "failures_near_pod_removal": near,
            "pod_removals": int(len(drops)), "cpu_ms_per_request": 1000 * cpu_s / len(req),
            "inflight_server_over_client": ratio, "max_server_inflight": float(np.nanmax(server)) if len(server) else np.nan,
            "max_client_outstanding": int(client.max()) if len(client) else 0,
            "users_peak": meta.get("normal", {}).get("users")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    root = Path(ap.parse_args().root)
    rows = []
    for rd in sorted(root.glob("*/*/run*")):
        if (rd / "requests.csv").exists() and (rd / "timeseries.csv").exists():
            r = analyse(rd)
            r.update(scaler=rd.parts[-3], load=rd.parts[-2], run=rd.name)
            rows.append(r)
    df = pd.DataFrame(rows)
    if df.empty:
        raise SystemExit(f"no runs under {root}")
    df["cpu_ratio_to_load_median"] = df.groupby("load").cpu_ms_per_request.transform(lambda x: x / x.median())
    df["flag_cpu_contention"] = (df.cpu_ratio_to_load_median > 1.5) | (df.cpu_ratio_to_load_median < 1 / 1.5)
    df.to_csv(root / "anomalies.csv", index=False)
    pd.set_option("display.width", 200)
    print("== 1. CPU-ms per request (flag: >1.5x or <1/1.5 of the median of the same load)")
    print(df[df.flag_cpu_contention][["scaler", "load", "run", "cpu_ms_per_request", "cpu_ratio_to_load_median"]].round(2).to_string(index=False) or "  none")
    print(f"   overall median {df.cpu_ms_per_request.median():.1f} CPU-ms/request; range {df.cpu_ms_per_request.min():.1f}-{df.cpu_ms_per_request.max():.1f}")
    f = df[df.failures > 0]
    print("\n== 2. Failed requests vs pod removal")
    if len(f):
        print(f[["scaler", "load", "run", "failures", "failures_near_pod_removal", "pod_removals"]].to_string(index=False))
        print(f"   {int(f.failures_near_pod_removal.sum())} of {int(f.failures.sum())} failures fall within [-6 s,+2 s] of a pod removal")
    else:
        print("   no failed requests")
    print("\n== 3. Server in-flight gauge over client outstanding requests (runs with >=5 outstanding)")
    print(df.groupby("scaler").inflight_server_over_client.describe()[["count", "mean", "min", "max"]].round(2).to_string())
    print(f"\nWrote {root / 'anomalies.csv'}")


if __name__ == "__main__":
    main()
