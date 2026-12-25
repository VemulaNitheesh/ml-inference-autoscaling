#!/usr/bin/env python3
"""Pick the ingress request-counter metric that Prometheus really has, and render the keda-ingress ScaledObject.

Tries, in this order, and takes the first that exists and grows when requests are sent through the ingress:
  1. nginx_ingress_controller_nginx_process_requests_total   (counted when nginx ACCEPTS a request, before the pod answers)
  2. nginx_ingress_controller_requests{ingress="ml-inference"} (counted when the request FINISHES; weaker, see paper note)
Writes results/v4/ingress_query.json and k8s/generated/scaledobject-keda-ingress.yaml (target and settings from results/targets.json,
so they are identical to the KEDA arm that counts inside the pod).
    URL_INGRESS=http://<minikube ip> python scripts/render_ingress_scaler.py
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROM = os.environ.get("PROM_URL", "http://localhost:9090")
URL = os.environ.get("URL_INGRESS", "").rstrip("/")
CANDIDATES = [
    # (metric to look for, query template, what the counter counts)
    ("nginx_ingress_controller_nginx_process_requests_total", "sum(rate(nginx_ingress_controller_nginx_process_requests_total[{w}]))", "request accepted by nginx"),
    ("nginx_ingress_controller_nginx_process_connections_total", 'sum(rate(nginx_ingress_controller_nginx_process_connections_total{{state="accepted"}}[{w}]))',
     "connection accepted by nginx (one connection per request with our generators)"),
    ("nginx_ingress_controller_requests", 'sum(rate(nginx_ingress_controller_requests{{ingress="ml-inference"}}[{w}]))', "request finished"),
]


def wait_present(metric, seconds=45):
    end = time.time() + seconds
    while time.time() < end:
        if q(f"count({metric})") is not None:
            return True
        time.sleep(5)
    return False


def counter_sum(metric, tpl):
    sel = metric + ('{state="accepted"}' if "connections" in metric else "")
    return q(f"sum({sel})") or 0


def q(expr):
    with urllib.request.urlopen(f"{PROM}/api/v1/query?query={urllib.parse.quote(expr)}", timeout=10) as r:
        res = json.load(r)["data"]["result"]
    return float(res[0]["value"][1]) if res else None


def send(n, threads=8):
    body = (ROOT / "load" / "payload.json").read_bytes()

    def one(_):
        req = urllib.request.Request(URL + "/predict", data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status
        except Exception:
            return 0
    with ThreadPoolExecutor(threads) as ex:
        return list(ex.map(one, range(n)))


def main():
    if not URL:
        sys.exit("set URL_INGRESS=http://<minikube ip>")
    targets = json.loads((ROOT / "results" / "targets.json").read_text())
    window = targets["window"]
    chosen = None
    for metric, tpl, what in CANDIDATES:
        if not wait_present(metric):
            print(f"  metric {metric}: not in Prometheus")
            continue
        before = counter_sum(metric, tpl)
        codes = send(300)
        after = before
        for _ in range(6):
            time.sleep(10)
            after = counter_sum(metric, tpl)
            if after - before >= 250:
                break
        print(f"  metric {metric}: counter {before:.0f} -> {after:.0f} after 300 requests through the ingress ({codes.count(200)} answered 200)")
        if after - before >= 250:
            chosen = (metric, tpl.format(w=window), what)
            break
    if not chosen:
        sys.exit("STOP: Prometheus has no growing ingress request counter. Check: kubectl -n ingress-nginx get pods; "
                 "kubectl -n monitoring get servicemonitor; Prometheus UI -> Status -> Targets (ingress-nginx-v4 must be UP).")
    metric, query, what = chosen
    out = ROOT / "results" / "v4"
    out.mkdir(parents=True, exist_ok=True)
    (out / "ingress_query.json").write_text(json.dumps({"metric": metric, "query": query, "counted_when": what}, indent=2))
    tpl = (ROOT / "k8s" / "templates" / "scaledobject-keda-ingress.yaml.tpl").read_text()
    for old, new in {"@@MAX_REPLICAS@@": str(targets["max_replicas"]), "@@REQUEST_RATE_TARGET@@": targets["request_rate_threshold_str"], "@@INGRESS_QUERY@@": query}.items():
        tpl = tpl.replace(old, new)
    assert "@@" not in tpl
    gen = ROOT / "k8s" / "generated"
    gen.mkdir(exist_ok=True)
    (gen / "scaledobject-keda-ingress.yaml").write_text(tpl)
    print(f"  chosen: {query}\n  wrote k8s/generated/scaledobject-keda-ingress.yaml (threshold {targets['request_rate_threshold_str']} req/s per pod)")


if __name__ == "__main__":
    main()
