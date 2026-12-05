#!/usr/bin/env python3
"""Recompute summary.json for existing runs with the current metric definitions (no cluster needed).

Uses only the raw files in each run folder (requests.csv, timeseries.csv, pod_lifecycle.csv) and the load
configuration stored in its meta.json. The previous summary is kept once as summary.legacy.json.

    python scripts/resummarize.py --root results/exp2_controlled
    python scripts/resummarize.py --root results/runs
"""
import argparse
import csv
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("C_RPS", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
import test_scaler_runs as H  # noqa: E402


class Replay:
    """Minimal stand-in for the live Collector: rebuilds its rows from the saved CSV files."""

    def __init__(self, d):
        self.rows, self.pods_seen = [], {}

        def num(r, k, cast=float):
            v = r.get(k, "")
            return None if v in ("", "None", "nan") else cast(v)
        for r in csv.DictReader(open(d / "timeseries.csv")):
            self.rows.append({"epoch": float(r["epoch"]), "hpa_current": num(r, "hpa_current", int),
                              "hpa_desired": num(r, "hpa_desired", int), "hpa_cpu_pct": num(r, "hpa_cpu_pct"),
                              "pods_total": int(float(r["pods_total"])), "pods_ready": int(float(r["pods_ready"])),
                              "cpu_m_total": float(r["cpu_m_total"]), "mem_mi_total": float(r["mem_mi_total"]),
                              "inflight_total": num(r, "inflight_total")})
        for r in csv.DictReader(open(d / "pod_lifecycle.csv")):
            self.pods_seen[r["pod"]] = {"created": float(r["created_epoch"]),
                                        "ready": float(r["ready_epoch"]) if r["ready_epoch"] else None, "terminating": None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    root = Path(ap.parse_args().root)
    n = 0
    for rd in sorted(root.glob("*/*/run*")):
        if not (rd / "meta.json").exists() or not (rd / "requests.csv").exists():
            continue
        meta = json.loads((rd / "meta.json").read_text())
        load = meta["load"]
        H.NORMAL.update(meta.get("normal", {})); H.BURST.update(meta.get("bursty", {})); H.HEAVY.update(meta.get("heavy", {}))
        legacy = rd / "summary.legacy.json"
        if (rd / "summary.json").exists() and not legacy.exists():
            legacy.write_text((rd / "summary.json").read_text())
        H.summarize(rd, load, Replay(rd))
        n += 1
    print(f"re-summarized {n} runs under {root}")


if __name__ == "__main__":
    main()
