#!/usr/bin/env python3
"""Prints the result of the gate stage in a few lines (calibration repeat, generator CPU, replicas needed with the open loop)."""
import json
from pathlib import Path

R = Path(__file__).resolve().parents[1] / "results" / "v4"


def load(n):
    try:
        return json.loads((R / n).read_text())
    except Exception:
        return None


c, g, n = load("calibration_repeat.json"), load("loadgen_cpu.json"), load("needed_replicas_open.json")
print("GATE REPORT (stage A)")
if c:
    print(f"  1. calibration repeat : C per pass {c['C_per_pass']} (v3 passes were {c['v3_passes']}); median {c['median_C']}; verdict {c['verdict']}")
else:
    print("  1. calibration repeat : not finished")
if g and g.get("summary"):
    s = g["summary"]
    print(f"  2. generator CPU      : closed {s['closed']['cpu_ms_per_request']} ms/request with {s['closed']['generator_cores']} cores of Locust; "
          f"open {s['open']['cpu_ms_per_request']} ms/request with {s['open']['generator_cores']} cores of the open-loop generator")
    print(f"                          extra pod CPU with Locust {s.get('extra_pod_cpu_cores_closed_vs_open')} cores; extra generator CPU {s.get('extra_generator_cores_closed_vs_open')} cores")
else:
    print("  2. generator CPU      : not finished")
if n:
    print("  3. replicas needed (open loop): " + "; ".join(f"{a}C = {d['needed']} (offered {d['rate']} req/s)" for a, d in n["amps"].items()))
else:
    print("  3. replicas needed    : not finished")
