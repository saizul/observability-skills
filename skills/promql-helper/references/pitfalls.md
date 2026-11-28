# PromQL pitfalls and their fixes

## rate() first, then aggregate

`sum(rate(x_total[5m]))` is right. `rate(sum(x_total)[5m:])` is wrong: when one target
restarts, its counter resets, and the sum drops; rate() treats that as a huge reset and
spikes. Without the subquery it is a type error ("expected range vector").

## Window length

A range needs at least two samples; use at least 4x the scrape interval (`[1m]` for 15s,
`[2m]` for 30s). In Grafana use `[$__rate_interval]`, which is never shorter than
4x the data source's scrape interval setting. `irate()` uses the last two samples only and
hides spikes between them at wide zoom levels; prefer `rate()` except for very short zooms.

## Histograms

- `histogram_quantile(q, ...)` needs `le` on every input series: aggregate with
  `sum by (le, ...)`, never plain `sum(...)`.
- Wrap buckets in `rate()`: raw `_bucket` counters give the quantile since process start.
- Quantiles cannot be averaged. To combine instances, sum the bucket rates, then compute.
- The result is interpolated within a bucket: if the SLO threshold is 300ms there must be
  an `le="0.3"` bucket for exact SLIs.
- Quantile is 0-1: `0.99`, not `99`.

## Binary operations match on all labels

`a / b` only pairs series with identical label sets (ignoring `__name__`).
`sum by (job) (errors) / sum by (job, instance) (requests)` returns nothing. Group both sides
the same way, or use `on (job)` with `group_left` / `group_right` for one-to-many joins.
Comparisons (`> 0.5`) filter series; add `bool` to get 0/1 instead.

## Counters versus gauges

- Counters (`_total`, `_count`, `_sum`, `_bucket`) only go up and reset on restart: always
  use `rate()` / `increase()`. Graphing a raw counter shows "uptime-shaped" lines.
- Gauges (memory, queue depth, temperature) can go down: `rate()` on them is wrong; use the
  value, `avg_over_time()`, `deriv()` or `delta()`.
- `increase()` extrapolates to the window edges, so small integer counts can show as 2.4.

## Regex matchers

- `=~` is fully anchored: `job=~"api"` equals `job="api"`; use `=` (faster).
- `label=~".*"` also matches series without the label; drop it, or use `=~".+"`.
- `{__name__=~"..."}` touches the whole index; name the metric when you can.

## Missing data

- `up == 0` cannot fire for a target that vanished from discovery: add `absent(up{job="x"})`.
- `sum()` of nothing is nothing, not 0. Append `or vector(0)` for stat panels that must show 0.

## Expensive queries

- Long subqueries (`[30d:1m]` = 43,200 evaluations per point) and `count by (user_id)` on
  high-cardinality labels are the usual causes of slow dashboards. Use recording rules.
- `topk()` in graphs re-ranks at every step, so series appear and disappear; compute the top
  set once in a variable query instead.
