#!/usr/bin/env python3
"""Repeat the single-pod calibration with a machine-speed check before every pass (reviewer point 6).

In the v3 calibration pass 1 gave C = 42 req/s and passes 2 and 3 gave C = 20 (the median, 20, was used). In pass 1 the pod
reached 49 req/s at its CPU limit; in passes 2 and 3 only 28 req/s at the same CPU, i.e. the CPU cost per request was
10 ms in one case and 18 ms in the other. This script repeats the pass PASSES times (default 5) and, before every pass, records
what could differ: machine speed (probe against the stored reference), CPU clock, load average, temperature, the pod's
name/uid/restart count, its resource limits and thread settings, and after the pass the restart count again. The v3 calibration
(results/calibration*, targets) is NOT touched: it is backed up and restored; the new passes are written to results/v4/calibration_repeat/.

    python scripts/recalibrate_v4.py                 # 5 passes x about 20 min
Environment: CAL_STEP_USERS (2), CAL_STEPS (40), CAL_STEP_S (30), PASSES (5).
Verdict: CONFIRMED if every pass gives C within 16..24 req/s (the v3 value 20 +-20%), otherwise NOT CONSISTENT (stop and ask).
"""
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("CAL_STEP_USERS", "2")
os.environ.setdefault("CAL_STEPS", "40")
os.environ.setdefault("CAL_STEP_S", "30")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import v4_common as C  # noqa: E402

H = C.H
sys.path.insert(0, str(C.ROOT / "tests"))
import calibrate_c as CAL  # noqa: E402
import platform_probe as P  # noqa: E402

PASSES = int(os.environ.get("PASSES", "5"))
OUTDIR = C.OUT / "calibration_repeat"
BACKUP = C.OUT / "calibration_v3_backup"
RES = C.ROOT / "results"


def machine_state():
    d = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "loadavg": os.getloadavg()}
    try:
        mhz = [float(l.split(":")[1]) for l in open("/proc/cpuinfo") if l.startswith("cpu MHz")]
        d["cpu_mhz_mean"], d["cpu_mhz_min"] = round(statistics.fmean(mhz)), round(min(mhz))
    except Exception:
        pass
    try:
        d["governor"] = open("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor").read().strip()
    except Exception:
        pass
    try:
        out = subprocess.run(["sensors"], capture_output=True, text=True, timeout=10).stdout
        for l in out.splitlines():
            if "Package id 0" in l or "Tctl" in l:
                d["temperature"] = l.strip()
                break
    except Exception:
        pass
    return d


def pod_state():
    pods = (H.kube_json("get", "pods", "-l", H.LABEL) or {"items": []})["items"]
    out = []
    for p in pods:
        st = (p["status"].get("containerStatuses") or [{}])[0]
        c = p["spec"]["containers"][0]
        out.append({"name": p["metadata"]["name"], "uid": p["metadata"]["uid"], "started": p["status"].get("startTime"),
                    "restarts": st.get("restartCount"), "last_state": st.get("lastState"), "resources": c.get("resources"),
                    "env": {e["name"]: e.get("value") for e in c.get("env", [])}, "image": c.get("image")})
    return out


def probe_ms(url, ref, wait_s=1200):
    """Machine-speed check: wait (up to wait_s) until the probe is within the allowed range, return the last result."""
    deadline = time.time() + wait_s
    while True:
        g = P.gate(url, ref, 1.5)
        if g["ok"] or time.time() >= deadline:
            return g
        print(f"  machine out of range ({g['ratio']:.2f}x the reference); waiting 60 s", flush=True)
        time.sleep(60)


def main():
    if H.prom_in_flight() is None:
        sys.exit(f"Prometheus not reachable at {H.PROM_URL}")
    ref = P.load_reference()
    if not ref:
        sys.exit("results/probe_reference.json is missing")
    OUTDIR.mkdir(parents=True, exist_ok=True)
    if not BACKUP.exists():
        BACKUP.mkdir(parents=True)
        if (RES / "calibration").exists():
            shutil.copytree(RES / "calibration", BACKUP / "calibration")
        if (RES / "calibration.json").exists():
            shutil.copy2(RES / "calibration.json", BACKUP / "calibration.json")
    url = H.service_url()
    info_path = OUTDIR / "passes.json"
    passes = json.loads(info_path.read_text()) if info_path.exists() else []
    done = {p["pass"] for p in passes}
    try:
        for k in range(1, PASSES + 1):
            if k in done:
                continue
            print(f"\n=== repeat calibration pass {k}/{PASSES}", flush=True)
            C.settle(1)
            before = {"machine": machine_state(), "pods": pod_state()}
            g = probe_ms(url, ref)
            before["probe"] = g
            print(f"  machine speed check before the pass: {g['probe_ms']:.1f} ms = {g['ratio']:.2f}x reference "
                  f"({'OK' if g['ok'] else 'OUT OF RANGE'}); clock {before['machine'].get('cpu_mhz_mean')} MHz; "
                  f"restarts {[p['restarts'] for p in before['pods']]}", flush=True)
            table = CAL.one_pass(k)
            after = {"machine": machine_state(), "pods": pod_state()}
            idx = CAL.compute_c(table)
            row = {"pass": k, "before": before, "after": after, "C": table[idx]["rps"] if idx is not None else None}
            if idx is not None:
                cpu, infl = CAL.operating_point(table, idx)
                row.update({"cpu_pct_at_C": round(cpu, 1)})
            sat = [r for r in table if r["users"] >= 56]
            if sat:
                row["plateau_rps"] = round(statistics.median(r["rps"] for r in sat), 1)
                row["plateau_cpu_pct"] = round(statistics.median(r["cpu_pct_of_request"] for r in sat if r["cpu_pct_of_request"]), 1)
                row["cpu_ms_per_request_at_plateau"] = round(row["plateau_cpu_pct"] / 100 * H.REQUEST_CPU_M / row["plateau_rps"], 1)
            at20 = [r for r in table if r["users"] == 20]
            if at20 and at20[0]["cpu_pct_of_request"]:
                row["cpu_ms_per_request_at_20_users"] = round(at20[0]["cpu_pct_of_request"] / 100 * H.REQUEST_CPU_M / at20[0]["rps"], 1)
            row["table"] = table
            passes.append(row)
            info_path.write_text(json.dumps(passes, indent=2))
            src = RES / "calibration" / f"pass{k}"
            if src.exists():
                dst = OUTDIR / f"pass{k}"
                shutil.rmtree(dst, ignore_errors=True)
                shutil.copytree(src, dst)
            print(f"  pass {k}: C = {row['C']} req/s, plateau {row.get('plateau_rps')} req/s at {row.get('plateau_cpu_pct')}% CPU "
                  f"({row.get('cpu_ms_per_request_at_plateau')} ms/request), same pod after the pass: "
                  f"{[p['uid'] for p in before['pods']] == [p['uid'] for p in after['pods']]}", flush=True)
    finally:   # the v3 calibration must stay exactly as it was
        shutil.rmtree(RES / "calibration", ignore_errors=True)
        if (BACKUP / "calibration").exists():
            shutil.copytree(BACKUP / "calibration", RES / "calibration")
        if (BACKUP / "calibration.json").exists():
            shutil.copy2(BACKUP / "calibration.json", RES / "calibration.json")
    cs = [p["C"] for p in passes if p["C"] is not None]
    lo, hi = 16.0, 24.0
    verdict = "CONFIRMED" if cs and all(lo <= c <= hi for c in cs) else "NOT CONSISTENT"
    summary = {"verdict": verdict, "C_per_pass": cs, "median_C": statistics.median(cs) if cs else None, "v3_passes": [42, 20, 20],
               "allowed_range": [lo, hi], "n_passes": len(cs)}
    (C.OUT / "calibration_repeat.json").write_text(json.dumps(summary, indent=2))
    print("\nC per pass:", cs, "| median", summary["median_C"], "| allowed", lo, "-", hi)
    for p in passes:
        b, a = p["before"], p["after"]
        print(f"  pass {p['pass']}: C={p['C']}  plateau {p.get('plateau_rps')} req/s  cost@20 users {p.get('cpu_ms_per_request_at_20_users')} ms  "
              f"probe {b['probe']['probe_ms']:.1f} ms  clock {b['machine'].get('cpu_mhz_mean')} MHz  load {b['machine']['loadavg'][0]:.1f}  "
              f"restarts {[x['restarts'] for x in b['pods']]}->{[x['restarts'] for x in a['pods']]}")
    print(f"\nVERDICT: {verdict}")
    if verdict != "CONFIRMED":
        print("STOP: the single-pod capacity is not reproducible, so the targets (16 req/s, 65% CPU) rest on an unstable calibration.\n"
              "Send this output to the assistant before anything else is run.")
        sys.exit(2)


if __name__ == "__main__":
    main()
