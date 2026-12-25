"""Helpers shared by the v4 measurement scripts (static replicas, closed- and open-loop generators, CPU sampling)."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "scripts"))
import test_scaler_runs as H  # noqa: E402

OUT = ROOT / "results" / "v4"
OUT.mkdir(parents=True, exist_ok=True)


def remove_autoscalers():
    for name in ("ml-inference-cpu", "ml-inference-inflight"):
        H.sh("kubectl", "delete", "hpa", name, "--ignore-not-found")
    for so in ("ml-inference-keda", "ml-inference-keda-cpu", "ml-inference-keda-ingress"):
        H.sh("kubectl", "delete", "scaledobject", so, "--ignore-not-found")


def settle(n, idle_wait_s=300):
    """Exactly n ready pods, no autoscaler, CPU idle, service warmed."""
    remove_autoscalers()
    H.sh("kubectl", "scale", "deployment", H.DEPLOYMENT, f"--replicas={n}")
    H.sh("kubectl", "rollout", "status", f"deployment/{H.DEPLOYMENT}", "--timeout=300s", timeout=330)
    deadline = time.time() + idle_wait_s
    while time.time() < deadline:
        pods = [p for p in H.live_pods() if "deletionTimestamp" not in p["metadata"]]
        top = H.top_pods()
        if len(pods) == n and all(H.pod_ready_time(p) for p in pods) and top and sum(c for c, _ in top.values()) <= H.IDLE_CPU_M * n:
            break
        time.sleep(8)
    for _ in range(30):
        try:
            H.http_predict()
        except Exception:
            time.sleep(1)


def closed_cmd(out_dir, stages, url):
    (out_dir / "request_logger.py").write_text(H.REQUEST_LOGGER)
    (out_dir / "shape.py").write_text(H.SHAPE_TEMPLATE.replace("__STAGES__", repr(stages)).replace("__SPAWN__", "50"))
    files = [ROOT / "load" / "locustfile.py", out_dir / "request_logger.py", out_dir / "shape.py"]
    cmd = [sys.executable, "-m", "locust", "-f", ",".join(map(str, files)), "--headless", "-H", url,
           "--logfile", str(out_dir / "locust.log"), "--exit-code-on-error", "0"]
    return cmd, {**os.environ, "RUN_DIR": str(out_dir), "USER_RPS": "1"}


def open_cmd(out_dir, stages, url):
    cmd = [sys.executable, str(ROOT / "load" / "openloop.py"), "--url", url, "--payload", str(ROOT / "load" / "payload.json"),
           "--stages", json.dumps(stages), "--out", str(out_dir / "requests.csv"), "--stats", str(out_dir / "openloop_stats.json"),
           "--timeout", os.environ.get("OPENLOOP_TIMEOUT_S", "10"), "--max-inflight", os.environ.get("OPENLOOP_MAX_INFLIGHT", "3000")]
    return cmd, dict(os.environ)


def run_generator(kind, out_dir, stages, url=None, on_started=None):
    """Run the closed-loop (Locust) or open-loop generator to the end; returns the Popen object after it finished."""
    out_dir.mkdir(parents=True, exist_ok=True)
    url = url or H.service_url()
    cmd, env = (closed_cmd if kind == "closed" else open_cmd)(out_dir, stages, url)
    with open(out_dir / f"{kind}.stdout", "w") as log:
        proc = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
        if on_started:
            on_started(proc)
        try:
            proc.wait(timeout=stages[-1][0] + 300)
        except subprocess.TimeoutExpired:
            proc.kill()
            raise
    return proc
