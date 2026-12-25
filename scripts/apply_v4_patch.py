#!/usr/bin/env python3
"""Prepare the repository for the v4 experiment (idempotent; every changed file is backed up as <file>.bak_before_v4).

  * tests/test_scaler_runs.py : adds the scaler "keda-ingress" (KEDA, request rate counted at the ingress in FRONT of the
                                pods); the platform-speed gate can probe another address (GATE_URL) than the load address
  * scripts/run_experiment.sh : runs exactly the test of (load, run): `-k bursty-run1` also matched bursty-run10, so in repetition 1
                                each scaler ran run 1 and run 10 back to back (found in the v3 closed-loop data)
                                the order of the scalers inside every repetition is now REALLY random (seeded Python
                                shuffle, order written to results/<experiment>/order.log). The old line
                                `shuf --random-source=<(yes ...)` returned the same order every time.
All edits are computed first and written only if every anchor was found, so a mismatch changes nothing.
    python scripts/apply_v4_patch.py
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
edits, problems = {}, []


def load(rel):
    p = ROOT / rel
    return p, (p.read_text() if p.exists() else None)


def sub(s, old, new, label):
    if s.count(old) != 1:
        problems.append(f"{label}: anchor found {s.count(old)} times (expected 1)")
        return s
    return s.replace(old, new, 1)


p, s = load("tests/test_scaler_runs.py")
if s is None:
    problems.append("tests/test_scaler_runs.py not found")
elif '"keda-ingress"' in s:
    print("harness: already supports keda-ingress")
else:
    s = sub(s, '    "keda-cpu": {"hpa": "ml-inference-keda-cpu", "manifest": GENERATED / "scaledobject-keda-cpu.yaml"},\n',
            '    "keda-cpu": {"hpa": "ml-inference-keda-cpu", "manifest": GENERATED / "scaledobject-keda-cpu.yaml"},\n'
            '    "keda-ingress": {"hpa": "ml-inference-keda-ingress", "manifest": GENERATED / "scaledobject-keda-ingress.yaml"},\n', "settings")
    s = sub(s, 'SCALEDOBJECT_NAME = os.environ.get("SCALEDOBJECT_NAME", "ml-inference-keda-cpu" if SCALER == "keda-cpu" else "ml-inference-keda")',
            'SCALEDOBJECT_NAME = os.environ.get("SCALEDOBJECT_NAME", {"keda-cpu": "ml-inference-keda-cpu", "keda-ingress": "ml-inference-keda-ingress"}.get(SCALER, "ml-inference-keda"))', "name")
    s = sub(s, '        if SCALER == "keda" and m.get("type") == "External":', '        if SCALER in ("keda", "keda-ingress") and m.get("type") == "External":', "check_targets")
    s = sub(s, '    if SCALER in ("keda", "keda-cpu"):\n', '    if SCALER in ("keda", "keda-cpu", "keda-ingress"):\n', "check_cluster/if")
    s = sub(s, '            elif SCALER == "keda" and TARGETS and trig.get(', '            elif SCALER in ("keda", "keda-ingress") and TARGETS and trig.get(', "check_cluster/threshold")
    s = sub(s, '    for _so in ("ml-inference-keda", "ml-inference-keda-cpu"):   # also removes KEDA\'s HPA\n',
            '    for _so in ("ml-inference-keda", "ml-inference-keda-cpu", "ml-inference-keda-ingress"):   # also removes KEDA\'s HPA\n', "activate")
    s = sub(s, "res = P.gate(service_url(), ref, GATE_FACTOR)", 'res = P.gate(os.environ.get("GATE_URL") or service_url(), ref, GATE_FACTOR)', "gate")
    edits[p] = s

p, s = load("scripts/run_experiment.sh")
if s is None:
    problems.append("scripts/run_experiment.sh not found")
elif "order.log" in s:
    print("run_experiment.sh: already randomises the order")
else:
    s = sub(s, '    for s in $(printf "%s\\n" "${SCALERS[@]}" | shuf --random-source=<(yes "$MODE-$run-$load")); do\n',
            '    ORDER=$(python3 -c \'import random, sys; a = sys.argv[2:]; random.Random(sys.argv[1]).shuffle(a); print(" ".join(a))\' "$MODE-$run-$load-$EXPERIMENT" "${SCALERS[@]}")\n'
            '    echo "run$run $load: $ORDER" >> "results/$EXPERIMENT/order.log"\n'
            '    for s in $ORDER; do\n', "shuffle")
    edits[p] = s

p, s = load("scripts/run_experiment.sh")
if s is not None:
    s = edits.get(p, s)
    old = 'SCALER=$s pytest tests/test_scaler_runs.py -v -s -k "${load}-run${run}" 2>&1'
    if "::test_run[" in s:
        print("run_experiment.sh: already selects the exact test")
    else:
        # `-k bursty-run1` is a substring match and also selects bursty-run10: in repetition 1 every scaler ran run 1 AND run 10
        s = sub(s, old, 'SCALER=$s pytest "tests/test_scaler_runs.py::test_run[${load}-run${run}]" -v -s 2>&1', "exact-test-id")
        edits[p] = s

if problems:
    print("NOT PATCHED. Problems:")
    for x in problems:
        print("  -", x)
    sys.exit(1)
for path, text in edits.items():
    bak = path.with_name(path.name + ".bak_before_v4")
    if not bak.exists():
        shutil.copy2(path, bak)
    path.write_text(text)
    print(f"patched {path.relative_to(ROOT)} (backup: {bak.name})")
if not edits:
    print("nothing to do")
