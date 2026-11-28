---
name: promql-helper
description: Write, explain and fix PromQL queries, with a static checker and a library of ready queries for RED/USE metrics, SLIs, error ratios, latency percentiles, saturation and capacity. The checker finds histogram_quantile() that drops the `le` label or skips rate(), rate() without a range or applied after sum(), raw counters, rate windows that are too short, typos in function names, `=~` that should be `=`, match-all selectors, divisions whose sides are grouped by different labels (empty results) and expensive subqueries; it reads expressions from the command line, .promql files, rule files and Grafana dashboards. Use when the user asks how to query something in Prometheus, Grafana or Mimir/Thanos/VictoriaMetrics, says a query returns no data, NaN, wrong numbers or is slow, wants p95/p99 latency, error rate or SLO queries, or pastes PromQL to review.
license: MIT
compatibility: Python 3.8+ standard library only (PyYAML optional). Static analysis; never queries Prometheus.
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# PromQL helper

Answer with a query that is correct first, then cheap. Always say which metric type the
query assumes (counter, gauge, histogram) and what one result series means.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- "How do I graph / alert on X in Prometheus?", "p99 latency per endpoint", "error rate"
- "My query returns no data / NaN / numbers that are too high", "the dashboard is slow"
- Reviewing PromQL in a dashboard JSON, rule file or code review

## When not to use

- Full alert rule review (for, labels, runbooks): `prometheus-alert-rules`
- SLO targets, error budgets and burn-rate alert generation: `slo-error-budget`
- LogQL (Loki) or TraceQL queries: different languages; this checker skips Loki targets

## Workflow

1. **Pin down the metric.** Ask for (or find in the code/exporter docs) the metric names,
   their type and labels. If the user can run queries, ask for the output of
   `count by (__name__) ({__name__=~"http_.*"})` or the exporter's `/metrics` page rather than
   guessing names. Counters end in `_total`; histograms have `_bucket`, `_sum`, `_count`.
2. **Start from the library.** [references/query-library.md](references/query-library.md) has
   tested patterns: request rate, error ratio, latency quantiles and averages, Apdex,
   saturation (CPU, memory, disk, file descriptors), Kubernetes restarts, capacity
   prediction and SLI ratios. Adapt names and labels; keep the structure.
3. **Check every query you write or receive.**
   ```bash
   python3 scripts/promql_check.py -e 'histogram_quantile(0.99, sum by (job) (rate(x_bucket[5m])))'
   python3 scripts/promql_check.py queries.promql            # blank line between expressions
   python3 scripts/promql_check.py dashboard.json rules/ --json
   python3 scripts/promql_check.py q.promql --min-rate-window 2m --fail-on high
   ```
   Exit 1 = findings at or above `--fail-on` (default `medium`), 2 = unreadable input.
4. **Explain the fix**, using [references/pitfalls.md](references/pitfalls.md) for the
   reasoning: rate before sum, keep `le`, match label sets in binary operations
   (`on()`/`ignoring()`/`group_left`), `$__rate_interval` in Grafana, counters reset.
5. **Mind the cost.** For queries over long ranges or many series, suggest a recording rule
   (`level:metric:operations` naming) and show it. Ask before suggesting anything that
   increases cardinality (new labels in `by`).
6. **Validate for real when possible.** If the user has access, ask them to run the query in
   the Prometheus UI (Table tab) for the last hour and paste the result count; `promtool query
   instant http://prometheus:9090 '<expr>'` works from a shell. Never assume a query works
   because it parses.

## Output

```
Query (p99 latency per route, seconds):

  histogram_quantile(0.99,
    sum by (le, route) (rate(http_request_duration_seconds_bucket{job="api"}[$__rate_interval])))

Why: rate() per bucket first, sum keeping `le` (required) and `route`, then the quantile.
Assumes a classic histogram; for native histograms drop `_bucket` and `le`.
promql_check.py: 0 findings. One series per route; unit seconds (Grafana unit "s").
```
