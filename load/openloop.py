#!/usr/bin/env python3
"""Open-loop load generator: requests are sent at a fixed rate whatever the replies do.

Locust users wait for each reply before sending the next request (closed loop), so a slow service receives
fewer requests. Here the send times are fixed in advance: a slow or overloaded service receives the same
request rate and its backlog grows, as it would with independent users on the internet.

    python load/openloop.py --url http://192.168.49.2:30080 --payload load/payload.json \
        --stages '[[120,12],[300,96],[480,12],[660,96],[840,12]]' --out requests.csv --stats stats.json

--stages is a list of [end_second, requests_per_second]. Writes the same CSV as the Locust logger
(timestamp,latency_ms,success,status). Safety limits (stated in the paper): each request has a total timeout
(default 10 s, a timeout is a failure) and at most --max-inflight requests may be outstanding; a request that
would exceed the cap is NOT sent and is logged as a failure with status 0 ("dropped") so that the offered
load stays honest. The stats file reports the scheduling lag, to show the planned rate was really kept.
"""
import argparse
import asyncio
import csv
import json
import resource
import statistics
import sys
import time
from pathlib import Path

import aiohttp


def raise_fd_limit(wanted):
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    target = min(hard, max(soft, wanted)) if hard != resource.RLIM_INFINITY else max(soft, wanted)
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
    except (ValueError, OSError):
        pass
    return resource.getrlimit(resource.RLIMIT_NOFILE)[0]


async def run(args):
    stages = json.loads(args.stages)
    body = Path(args.payload).read_bytes()
    out = open(args.out, "w", newline="", buffering=1)
    writer = csv.writer(out)
    writer.writerow(["timestamp", "latency_ms", "success", "status"])
    cap = args.max_inflight
    st = {"planned": 0, "sent": 0, "dropped": 0, "max_inflight": 0, "inflight": 0}
    lags = []
    connector = aiohttp.TCPConnector(limit=0, force_close=True, ttl_dns_cache=300)
    timeout = aiohttp.ClientTimeout(total=args.timeout, connect=min(5.0, args.timeout))
    headers = {"Content-Type": "application/json", "Connection": "close"}
    url = args.url.rstrip("/") + "/predict"
    async with aiohttp.ClientSession(connector=connector, timeout=timeout, headers=headers) as session:
        async def fire():
            if st["inflight"] >= cap:
                st["dropped"] += 1
                writer.writerow([f"{time.time():.3f}", f"{args.timeout * 1000:.1f}", 0, 0])
                return
            st["inflight"] += 1
            st["sent"] += 1
            st["max_inflight"] = max(st["max_inflight"], st["inflight"])
            wall, mono = time.time(), time.monotonic()
            status, ok = 0, False
            try:
                async with session.post(url, data=body) as r:
                    await r.read()
                    status = r.status
                    ok = 200 <= status < 400
            except Exception:
                status, ok = 0, False
            finally:
                st["inflight"] -= 1
            writer.writerow([f"{wall:.3f}", f"{(time.monotonic() - mono) * 1000:.1f}", int(ok), status])

        tasks = set()
        t0 = time.monotonic()
        start = 0.0
        for end, rate in stages:
            if rate > 0:
                interval = 1.0 / rate
                t = start
                while t < end:
                    delay = (t0 + t) - time.monotonic()
                    if delay > 0:
                        await asyncio.sleep(delay)
                    lags.append(max(0.0, time.monotonic() - (t0 + t)))
                    st["planned"] += 1
                    task = asyncio.create_task(fire())
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)
                    t += interval
            else:
                await asyncio.sleep(max(0.0, (t0 + end) - time.monotonic()))
            start = end
        if tasks:
            await asyncio.wait(tasks, timeout=args.timeout + 10)
    out.close()
    lags.sort()
    stats = {**{k: v for k, v in st.items() if k != "inflight"}, "duration_s": time.monotonic() - t0,
             "lag_ms_median": 1000 * statistics.median(lags) if lags else 0.0,
             "lag_ms_p99": 1000 * lags[int(0.99 * (len(lags) - 1))] if lags else 0.0,
             "lag_ms_max": 1000 * lags[-1] if lags else 0.0, "timeout_s": args.timeout, "max_inflight_cap": cap}
    if args.stats:
        Path(args.stats).write_text(json.dumps(stats, indent=2))
    print(json.dumps(stats))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--payload", required=True)
    ap.add_argument("--stages", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--stats")
    ap.add_argument("--timeout", type=float, default=10.0)
    ap.add_argument("--max-inflight", type=int, default=2000)
    args = ap.parse_args()
    fds = raise_fd_limit(args.max_inflight + 500)
    if fds < args.max_inflight + 100:
        args.max_inflight = max(100, fds - 100)
        print(f"file-descriptor limit {fds}: in-flight cap lowered to {args.max_inflight}", file=sys.stderr)
    sys.exit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
