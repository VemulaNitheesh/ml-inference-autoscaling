#!/usr/bin/env python3
"""Reads the ingress pilot (keda-ingress at 3C, open loop) and says whether KEDA scales when the rate is counted in front of the pods."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "results"
runs = sorted((R / "exp9_v4_pilot_amp3C" / "keda-ingress" / "bursty").glob("run*"))
rows = []
sg = None
if (R / "v4" / "signals.csv").exists():
    sg = pd.read_csv(R / "v4" / "signals.csv").apply(pd.to_numeric, errors="coerce")
for rd in runs:
    if not (rd / "summary.json").exists():
        continue
    s = json.loads((rd / "summary.json").read_text())
    m = json.loads((rd / "meta.json").read_text())["bursty"]
    ts = pd.read_csv(rd / "timeseries.csv")
    t0 = pd.read_csv(rd / "requests.csv", usecols=["timestamp"]).timestamp.min()
    d = {"run": rd.name, "peak_replicas": s["peak_replicas"], "failed_pct": round(100 * s["failures"] / max(s["requests"], 1), 1),
         "slow_or_failed_pct": round(100 * s["slo_violation_rate"], 1),
         "scale_up_s": (s.get("scale_response_s_per_step") or [None])[0],
         "max_signal_per_pod": round(float(pd.to_numeric(ts.hpa_metric_current, errors="coerce").max()), 1)}
    if sg is not None:
        on = t0 + m["lead"]
        w = sg[(sg.epoch >= on + 20) & (sg.epoch < on + m["spike_s"])]
        if len(w):
            d["pod_counter_saw_pct_of_offered"] = round(100 * w.pod_rate_15s.mean() / m["spike"])
            d["ingress_counter_saw_pct_of_offered"] = round(100 * w.ingress_rate_15s.mean() / m["spike"]) if w.ingress_rate_15s.notna().any() else None
    rows.append(d)
if not rows:
    sys.exit("no finished pilot runs found in results/exp9_v4_pilot_amp3C/keda-ingress/bursty")
df = pd.DataFrame(rows)
print(df.to_string(index=False))
scaled = int((df.peak_replicas >= 3).sum())
if scaled == len(df):
    verdict = "SCALES: with the rate counted in front of the pods KEDA scaled up in every pilot run"
elif scaled == 0:
    verdict = "DOES NOT SCALE: even counted in front of the pods KEDA stayed small in every pilot run"
else:
    verdict = f"MIXED: KEDA scaled up (3+ replicas) in {scaled} of {len(df)} pilot runs"
print("\nPILOT VERDICT:", verdict)
(R / "v4").mkdir(exist_ok=True)
(R / "v4" / "pilot_verdict.json").write_text(json.dumps({"verdict": verdict, "runs": rows}, indent=2))
print("Either outcome is a result (it says whether the earlier failure came from where the rate was counted). The full runs can go ahead.")
