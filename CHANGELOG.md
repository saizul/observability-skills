# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-11-28

### Added

- `prometheus-alert-rules`: `alert_rules_lint.py` for rule files, PrometheusRule CRDs and
  `/api/v1/rules` JSON (missing `for`, severity, summary, description and runbook, `$value`
  and high-cardinality labels, missing thresholds, short rate windows, irate in alerts, rate
  on gauges, invalid names and durations, duplicate groups/alerts, recording rule naming);
  check reference and alerting guidelines.
- `promql-helper`: `promql_check.py` (histogram_quantile without `le` or rate, rate without
  range or over an aggregation, raw counters, unknown functions, regex matchers, label-set
  mismatches in divisions, expensive subqueries) reading expressions, `.promql` files, rule
  files and dashboards; a tested query library and pitfalls guide.
- `slo-error-budget`: `slo_calc.py` (budget, status, burn rate, nines table and generated
  multiwindow multi-burn-rate recording and alerting rules for availability and latency
  SLIs); SLI selection guide and error budget policy template.
- `grafana-dashboard-audit`: `dashboard_audit.py` (hard-coded datasources, deprecated
  Angular panels, units, titles, duplicate ids, refresh rate, panel count, undefined/unused
  variables, All values, counters without rate, fixed rate windows); design checklist.
- `log-error-clustering`: `log_cluster.py` (JSON lines, logfmt and plain logs, stack trace
  joining, template clustering, redaction, baseline comparison, gzip input).
- `incident-postmortem`: `postmortem_timeline.py` (timeline from text/CSV/JSON notes,
  TTD/TTA/TTM/TTR, milestone validation, postmortem draft); blameless writing guide.
- `uptime-synthetic-checks`: `uptime_plan.py` (plan linter and Blackbox Exporter modules,
  scrape configs and alert rules); example plan and check design guide.
- `otel-collector-review`: `otelcol_lint.py` (pipeline wiring, connectors, memory_limiter
  and batch, TLS, hard-coded secrets, retries and queues, extensions); production gateway
  baseline config.
- Claude Code plugin marketplace manifest, `tools/validate_skills.py`, CI and release workflows.

[Unreleased]: https://github.com/saizul/observability-skills/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/saizul/observability-skills/releases/tag/v0.1.0
