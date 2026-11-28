# PromQL query library

Every `promql` block below is checked by `tests/test_promql_helper.py` with
`promql_check.py`. Replace metric and label names with the user's. In Grafana, replace
`[5m]` with `[$__rate_interval]` for graphs; keep fixed windows in alert and recording rules.

## Traffic, errors, duration (RED)

Requests per second per job:

```promql
sum by (job) (rate(http_requests_total[5m]))
```

Error ratio (0-1) per job, 5xx only:

```promql
sum by (job) (rate(http_requests_total{code=~"5.."}[5m]))
  /
sum by (job) (rate(http_requests_total[5m]))
```

p99 latency per route (classic histogram, seconds):

```promql
histogram_quantile(0.99, sum by (le, route) (rate(http_request_duration_seconds_bucket[5m])))
```

p99 latency from a native histogram:

```promql
histogram_quantile(0.99, sum by (route) (rate(http_request_duration_seconds[5m])))
```

Average latency (sum / count):

```promql
sum by (job) (rate(http_request_duration_seconds_sum[5m]))
  /
sum by (job) (rate(http_request_duration_seconds_count[5m]))
```

Share of requests faster than 300ms (latency SLI; the bucket must exist):

```promql
sum(rate(http_request_duration_seconds_bucket{le="0.3"}[5m]))
  /
sum(rate(http_request_duration_seconds_count[5m]))
```

Apdex with T = 0.3s, tolerating 1.2s:

```promql
(
  sum(rate(http_request_duration_seconds_bucket{le="0.3"}[5m]))
  + sum(rate(http_request_duration_seconds_bucket{le="1.2"}[5m]))
) / 2 / sum(rate(http_request_duration_seconds_count[5m]))
```

## SLIs over the SLO window

Availability over 30 days (use a recording rule at 5m and `avg_over_time` for long windows
if this is slow):

```promql
1 - (
  sum(increase(http_requests_total{job="api",code=~"5.."}[30d]))
  /
  sum(increase(http_requests_total{job="api"}[30d]))
)
```

Error budget remaining for a 99.9% SLO (1 = untouched, 0 = spent, negative = overspent):

```promql
1 - (
  (
    sum(increase(http_requests_total{job="api",code=~"5.."}[30d]))
    /
    sum(increase(http_requests_total{job="api"}[30d]))
  ) / 0.001
)
```

Burn rate over the last hour for a 99.9% SLO (1 = exactly on budget):

```promql
(
  sum(rate(http_requests_total{job="api",code=~"5.."}[1h]))
  /
  sum(rate(http_requests_total{job="api"}[1h]))
) / 0.001
```

## Saturation (USE)

CPU utilisation per node (0-1):

```promql
1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m]))
```

Memory in use per node (0-1):

```promql
1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)
```

Disk full within 4 hours (predictive):

```promql
predict_linear(node_filesystem_avail_bytes{fstype!~"tmpfs|overlay"}[6h], 4 * 3600) < 0
```

File descriptors used (0-1):

```promql
process_open_fds / process_max_fds
```

Container CPU throttling ratio:

```promql
sum by (namespace, pod) (rate(container_cpu_cfs_throttled_periods_total[5m]))
  /
sum by (namespace, pod) (rate(container_cpu_cfs_periods_total[5m]))
```

Container memory vs limit:

```promql
sum by (namespace, pod) (container_memory_working_set_bytes{container!=""})
  /
sum by (namespace, pod) (kube_pod_container_resource_limits{resource="memory"})
```

## Kubernetes and availability

Pods restarting in the last hour:

```promql
sum by (namespace, pod) (increase(kube_pod_container_status_restarts_total[1h])) > 3
```

Targets down:

```promql
up == 0
```

Job missing entirely (no targets discovered):

```promql
absent(up{job="api"})
```

## Top-N and comparisons

Top 5 routes by error rate:

```promql
topk(5, sum by (route) (rate(http_requests_total{code=~"5.."}[5m])))
```

Traffic compared with the same time last week:

```promql
sum(rate(http_requests_total[5m]))
  /
sum(rate(http_requests_total[5m] offset 1w))
```

Errors joined with build info (one-to-many, keeps the version label):

```promql
sum by (job, instance) (rate(http_requests_total{code=~"5.."}[5m]))
  * on (job, instance) group_left (version)
max by (job, instance, version) (app_build_info)
```
