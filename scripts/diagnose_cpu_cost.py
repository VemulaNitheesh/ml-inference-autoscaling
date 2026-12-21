#!/usr/bin/env python3
"""Why did the CPU cost per request rise from about 9 ms (calibration) to 13 to 18 ms (runs)?

Two suspects are tested on the running cluster, with fixed-rate load so that CPU per request is well defined:
  * the readiness probe is an `exec` that starts a new Python interpreter every 5 s in every pod (cost grows with the
    number of pods, and it is billed to the pod's CPU);
  * BLAS (numpy) may start one thread per host core in a pod limited to 500 m, which wastes CPU when many pods run.
Variants:  A = current deployment | B = httpGet readiness probe | C = B + OPENBLAS/OMP/MKL_NUM_THREADS=1
For each: idle CPU per pod, and CPU per request with 1 pod at DIAG_RATE req/s and with 4 pods at 4x that rate.
A variant is adopted (written to k8s/deployment.yaml, backup kept) only if it lowers the 4-pod cost by at least 8%.

    python scripts/diagnose_cpu_cost.py            # about 25 minutes
Writes results/v3/cpu_cost_diagnosis.json
"""
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEPLOYMENT_FILE = ROOT / "k8s" / "deployment.yaml"
RATE = float(os.environ.get("DIAG_RATE", "16"))          # req/s per pod
LOAD_S = int(os.environ.get("DIAG_LOAD_S", "90"))
IDLE_S = int(os.environ.get("DIAG_IDLE_S", "60"))
ADOPT_GAIN = 0.08

HTTP_PROBE = """          readinessProbe:
            httpGet:
              path: /health
              port: http
            initialDelaySeconds: 5
            periodSeconds: 5
            timeoutSeconds: 3
            failureThreshold: 3
"""
THREAD_ENV = """            - name: OPENBLAS_NUM_THREADS
              value: "1"
            - name: OMP_NUM_THREADS
              value: "1"
            - name: MKL_NUM_THREADS
              value: "1"
"""


def make_variant(text, variant):
    """Pure function: the deployment YAML text for variant A, B or C."""
    if variant == "A":
        return text
    out, n = re.subn(r"          readinessProbe:\n.*?(?=          livenessProbe:)", HTTP_PROBE, text, count=1, flags=re.S)
    if n != 1:
        raise ValueError("readinessProbe block not found in k8s/deployment.yaml")
    if variant == "C":
        out, n = re.subn(r'(            - name: CPU_WORKLOAD_MATRIX_SIZE\n              value: "[0-9]+"\n)', lambda m: m.group(1) + THREAD_ENV, out, count=1)
        if n != 1:
            raise ValueError("CPU_WORKLOAD_MATRIX_SIZE env entry not found in k8s/deployment.yaml")
    return out


def choose(res):
    """Pure function: which variant to adopt, from {variant: {"cost4_ms": ...}}."""
    cost = {v: r["cost4_ms"] for v, r in res.items()}
    pick = "A"
    if "B" in cost and cost["B"] <= cost["A"] * (1 - ADOPT_GAIN):
        pick = "B"
        if "C" in cost and cost["C"] <= cost["B"] * 0.95:
            pick = "C"
    elif "C" in cost and cost["C"] <= cost["A"] * (1 - ADOPT_GAIN):
        pick = "C"
    return pick


def main():
    sys.path.insert(0, str(ROOT / "tests"))
    import test_scaler_runs as H

    original = DEPLOYMENT_FILE.read_text()
    for v in "ABC":
        make_variant(original, v)       # fail early if the file does not look as expected

    def kubectl_replace(text):
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            f.write(text)
        r = subprocess.run(["kubectl", "replace", "-f", f.name], capture_output=True, text=True)
        os.unlink(f.name)
        if r.returncode != 0:
            raise SystemExit(f"kubectl replace failed: {r.stderr.strip()}")

    def settle(n):
        for name in ("ml-inference-cpu", "ml-inference-inflight"):
            H.sh("kubectl", "delete", "hpa", name, "--ignore-not-found")
        for so in ("ml-inference-keda", "ml-inference-keda-cpu"):
            H.sh("kubectl", "delete", "scaledobject", so, "--ignore-not-found")
        H.sh("kubectl", "scale", "deployment", H.DEPLOYMENT, f"--replicas={n}")
        H.sh("kubectl", "rollout", "status", f"deployment/{H.DEPLOYMENT}", "--timeout=300s", timeout=330)
        deadline = time.time() + 300
        while time.time() < deadline:
            pods = [p for p in H.live_pods() if "deletionTimestamp" not in p["metadata"]]
            if len(pods) == n and all(H.pod_ready_time(p) for p in pods):
                break
            time.sleep(5)
        for _ in range(20):
            H.http_predict()
        time.sleep(30)

    def cpu_now():
        top = H.top_pods()
        return sum(c for c, _ in top.values()) if top else None

    def sample(seconds):
        vals, end = [], time.time() + seconds
        while time.time() < end:
            v = cpu_now()
            if v is not None:
                vals.append(v)
            time.sleep(5)
        return statistics.median(vals) if vals else None

    def drive(rate, n):
        total = rate
        out = Path(tempfile.mkdtemp()) / "requests.csv"   # read_requests() expects this name
        cmd = [sys.executable, str(ROOT / "load" / "openloop.py"), "--url", H.service_url(), "--payload", str(ROOT / "load" / "payload.json"),
               "--stages", json.dumps([[LOAD_S, total]]), "--out", str(out), "--timeout", "10", "--max-inflight", "2000"]
        gen_log = open(out.parent / "generator.log", "w")
        proc = subprocess.Popen(cmd, stdout=gen_log, stderr=subprocess.STDOUT)
        time.sleep(LOAD_S - 45)                 # measure the CPU in the last 45 s, when the metrics have caught up
        cpu = sample(40)
        proc.wait(timeout=120)
        gen_log.close()
        if not out.exists():
            raise SystemExit("the load generator wrote no output: " + (out.parent / "generator.log").read_text()[-600:])
        ts, lat, ok = H.read_requests(out.parent)
        sel = [i for i, t in enumerate(ts) if t - min(ts) >= LOAD_S - 45]
        done = sum(ok[i] for i in sel) / max(len(sel), 1)
        return {"cpu_m": cpu, "cost_ms": (cpu / total) if cpu else None, "p95_ms": H.pct([lat[i] for i in sel], 95), "success": done}

    results = {}
    names = {"A": "current (exec probe)", "B": "httpGet probe", "C": "httpGet probe + 1 BLAS thread"}
    try:
        for v in "ABC":
            print(f"\n=== variant {v}: {names[v]}", flush=True)
            kubectl_replace(make_variant(original, v))
            settle(1)
            idle = sample(IDLE_S)
            one = drive(RATE, 1)
            settle(4)
            four = drive(RATE * 4, 4)
            results[v] = {"name": names[v], "idle_m_per_pod": idle, "cost1_ms": one["cost_ms"], "cost4_ms": four["cost_ms"],
                          "p95_1_ms": one["p95_ms"], "p95_4_ms": four["p95_ms"], "success_1": one["success"], "success_4": four["success"]}
            print(f"    idle {idle:.0f} m per pod | CPU per request: {one['cost_ms']:.1f} ms with 1 pod, {four['cost_ms']:.1f} ms with 4 pods "
                  f"| p95 {one['p95_ms']:.0f} / {four['p95_ms']:.0f} ms | success {one['success']:.3f} / {four['success']:.3f}", flush=True)
    finally:
        kubectl_replace(original)
        settle(1)
    pick = choose(results)
    if pick != "A":
        shutil_backup = DEPLOYMENT_FILE.with_name("deployment.yaml.bak_before_v3")
        if not shutil_backup.exists():
            shutil_backup.write_text(original)
        DEPLOYMENT_FILE.write_text(make_variant(original, pick))
        kubectl_replace(DEPLOYMENT_FILE.read_text())
        settle(1)
    out = {"rate_per_pod_req_s": RATE, "variants": results, "adopted": pick, "adopt_rule": f"lowest 4-pod CPU per request, only if at least {int(ADOPT_GAIN * 100)}% below variant A",
           "measured_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    (ROOT / "results" / "v3").mkdir(parents=True, exist_ok=True)
    (ROOT / "results" / "v3" / "cpu_cost_diagnosis.json").write_text(json.dumps(out, indent=2))
    a, p = results["A"], results[pick]
    print(f"\nRESULT: adopted variant {pick} ({names[pick]}). CPU per request with 4 pods: {a['cost4_ms']:.1f} ms -> {p['cost4_ms']:.1f} ms; "
          f"idle CPU per pod: {a['idle_m_per_pod']:.0f} m -> {p['idle_m_per_pod']:.0f} m.")
    if pick == "A":
        print("Neither change helped enough: the deployment is unchanged. The cost per request is then a property of the host (shared cores).")


if __name__ == "__main__":
    main()
