# Controlled autoscaling experiment (Experiment 2)

Compares three scalers on the same FastAPI RandomForest service, under three loads, 3 runs each.

| ID | Scaler | Signal | Controller |
|---|---|---|---|
| A `cpu-hpa` | HPA | CPU, 50% of request | HPA + metrics-server |
| B `hpa-inflight` | HPA | in-flight requests per pod, target 5 | HPA + prometheus-adapter |
| C `keda` | KEDA | in-flight requests, threshold 5 | KEDA (Prometheus scaler) |

A vs B isolates the effect of the **signal**; B vs C isolates the effect of the **controller / metrics pipeline**.

## What changed from Experiment 1 (saturation)

| Problem seen in Experiment 1 | Change |
|---|---|
| Users had zero think time, so a "4-user baseline" already saturated a pod and CPU HPA scaled up before the first spike | Each user sends ~1 req/s (`USER_RPS=1`), so users ~= requests/sec |
| Load levels were arbitrary and `normal` hit the replica ceiling | Levels are multiples of C (one pod's measured capacity), `maxReplicas` is 8 |
| No heavy load | Added `heavy` (ramp to 3C, hold) |
| `time_to_peak_s` negative, `scale_response` NaN for bursty | Measured per load step (from each spike start) |
| Scaler configs differed (only KEDA had an explicit scale-up policy) | Identical `behavior` block in all three |
| Scalers run one after another (time drift) | Runs are interleaved, scaler order shuffled per run |
| No warm-up | One discarded warm-up run per scaler |
| Scaler switched by hand | Harness activates the chosen scaler and removes the others |

Experiment 1 data stays valid as a separate **saturation-load** experiment (`results/exp1_saturation`).

## Load definitions (C = requests/sec one pod sustains with p95 <= 500 ms)

| Load | Pattern | Default level |
|---|---|---|
| normal | steady, 8 min | 1.0 C |
| bursty | 3 min baseline, then 3 x (60 s spike, 180 s gap), 3 min tail | 0.25 C baseline, 2.0 C spike |
| heavy | linear ramp 2 min, hold 6 min | 3.0 C |

Override with `MULT_NORMAL`, `MULT_BURSTY_BASE`, `MULT_BURSTY_SPIKE`, `MULT_HEAVY`. Note that CPU HPA targets 50% of the
250m *request* (25% of the 500m limit), so it needs roughly 4 pods per C of load; 3C therefore pushes it to the 8-pod ceiling.

## Output

`results/exp2_controlled/<scaler>/<load>/run<N>/` holds `requests.csv`, `timeseries.csv`, `pods.csv`, `pod_lifecycle.csv`,
`events.log`, `hpa_describe.log`, `meta.json`, `summary.json` and Locust files. After a full run,
`results/exp2_controlled/comparison.csv` and `figures/*.png` are generated.

## Known limits (state these in the paper)
- Single-node Minikube, one model with a synthetic CPU workload, 3 runs per case (mean +- std, no significance tests).
- Load is still partly closed-loop: if responses take longer than 1 s a user falls behind its 1 req/s rate.
- KEDA polls every 5 s, the adapter relists every 15 s, HPA syncs every 15 s: these delays are part of what is compared.
- Timings are accurate to about +- 2-5 s (2 s sampling, Kubernetes 1 s timestamps).
- `inflight_max` can exceed the number of users because abandoned requests may still be counted server-side (not verified).
