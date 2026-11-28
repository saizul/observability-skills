# Alerting guidelines

## Page on symptoms, ticket on causes

- **Page** (severity `critical`): users are affected now or will be within the hour. Error
  ratio, latency SLO burn, full disk in < 4h, certificate expired, all replicas down.
- **Ticket** (severity `warning`): needs work this week. Disk full in 3 days, one replica of
  three down, certificate expires in 14 days, backup older than 26h.
- **No alert**: CPU at 90% with fine latency, a single pod restart, a node with high load.
  Put these on dashboards.

## Rule template

```yaml
- alert: CheckoutHighErrorRate
  expr: |
    sum(rate(http_requests_total{job="checkout",code=~"5.."}[5m]))
      / sum(rate(http_requests_total{job="checkout"}[5m])) > 0.05
  for: 10m
  keep_firing_for: 5m          # Prometheus 2.42+: avoids resolve/fire flapping
  labels:
    severity: critical
    team: payments             # used by Alertmanager routes
  annotations:
    summary: "Checkout 5xx above 5% ({{ $value | humanizePercentage }})"
    description: "Customers cannot pay. Started after the last deploy? Check the release dashboard."
    runbook_url: https://example.com/runbooks/checkout#high-error-rate
    dashboard: https://grafana.example.com/d/checkout
```

## Template functions

`{{ $labels.instance }}`, `{{ $value }}`, `humanize`, `humanizePercentage`,
`humanizeDuration`, `humanize1024`, `printf "%.2f"`. They belong in annotations only.

## Thresholds that do not flap

- Use ratios (errors / requests), not absolute counts that change with traffic.
- Add a minimum traffic guard: `... > 0.05 and sum(rate(http_requests_total[5m])) > 1`.
- Use `for` plus `keep_firing_for` instead of tightening thresholds.
- For predictive disk alerts: `predict_linear(node_filesystem_avail_bytes[6h], 4*3600) < 0`.

## Missing data

An alert on `up == 0` never fires when the target disappeared from service discovery.
Add `absent(up{job="checkout"})` (or `absent_over_time(...[10m])`) per critical job, and run a
`Watchdog` alert (`vector(1)`) routed to a dead man's switch so a broken pipeline is noticed.

## Before deleting an alert

Check its firing history (`ALERTS_FOR_STATE`, Alertmanager history or the on-call tool).
An alert that fired 40 times last month and was never acted on is noise; one that never
fired may still guard a rare failure. Ask the owner.
