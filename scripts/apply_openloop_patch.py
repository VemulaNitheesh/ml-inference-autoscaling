#!/usr/bin/env python3
"""Add the open-loop load generator option to tests/test_scaler_runs.py, in place (idempotent, with a backup).

After the patch, LOADGEN=openloop makes the harness send requests at a fixed rate (load/openloop.py) instead of
using Locust. Everything else (cluster reset, speed gate, recorder, summary) is unchanged.
    python scripts/apply_openloop_patch.py
"""
import shutil
import sys
from pathlib import Path

path = Path(__file__).resolve().parents[1] / "tests" / "test_scaler_runs.py"
s = path.read_text()
if "def run_openloop" in s:
    print("harness already supports LOADGEN=openloop: nothing to do")
    sys.exit(0)

NEW = '''def run_openloop(load, run_dir):
    """Open-loop alternative to Locust: the same stages, but requests are sent at a fixed rate (1 user = 1 req/s)."""
    if load == "normal":
        stages = [(NORMAL["seconds"], NORMAL["users"])]
    else:
        stages = burst_stages() if load == "bursty" else heavy_stages()
    cmd = [sys.executable, str(ROOT / "load" / "openloop.py"), "--url", service_url(),
           "--payload", str(ROOT / "load" / "payload.json"), "--stages", json.dumps(stages),
           "--out", str(run_dir / "requests.csv"), "--stats", str(run_dir / "openloop_stats.json"),
           "--timeout", os.environ.get("OPENLOOP_TIMEOUT_S", "10"),
           "--max-inflight", os.environ.get("OPENLOOP_MAX_INFLIGHT", "2000")]
    with open(run_dir / "openloop.stdout", "w") as out:
        proc = subprocess.run(cmd, stdout=out, stderr=subprocess.STDOUT, timeout=stages[-1][0] + 300)
    assert proc.returncode == 0, f"open-loop generator exited with {proc.returncode}; see {run_dir / 'openloop.stdout'}"
    return cmd


def run_locust(load, run_dir):
    if os.environ.get("LOADGEN", "locust") == "openloop":
        return run_openloop(load, run_dir)
'''
anchor = "def run_locust(load, run_dir):\n"
problems = []
if s.count(anchor) != 1:
    problems.append("could not find 'def run_locust(load, run_dir):' exactly once")
for needed in ("burst_stages", "heavy_stages", "service_url", "NORMAL", "import json", "import subprocess"):
    if needed not in s:
        problems.append(f"harness lacks '{needed}'")
if problems:
    print("PATCH NOT APPLIED:", "; ".join(problems)); sys.exit(1)
shutil.copy(path, path.with_suffix(".py.bak_before_openloop"))
s = s.replace(anchor, NEW, 1)
meta_anchor = '"user_rps": os.environ.get("USER_RPS", "1"),'
if s.count(meta_anchor) == 1:
    s = s.replace(meta_anchor, meta_anchor + ' "load_generator": os.environ.get("LOADGEN", "locust"),', 1)
else:
    print("note: run metadata will not record the load generator (anchor not found); results are unaffected")
path.write_text(s)
compile(s, str(path), "exec")
print("patched OK: LOADGEN=openloop is now available (backup: tests/test_scaler_runs.py.bak_before_openloop)")
