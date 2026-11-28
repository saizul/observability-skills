---
name: prometheus-alert-rules
description: Review and fix Prometheus alerting and recording rules with a deterministic linter - missing `for`, missing severity label, summary, description and runbook_url, $value in labels (flapping alerts), high-cardinality labels (user_id, path, request_id) in `by` clauses and alert labels, expressions without a threshold, rate() windows shorter than the scrape interval allows, irate in alerts, rate on gauges, invalid durations and names, duplicate groups and alerts, recording rule naming (level:metric:operations). Reads rule files, Kubernetes PrometheusRule CRDs and /api/v1/rules JSON. Use when the user shares a Prometheus rules YAML, asks to review or write alert rules, complains about noisy, flapping or useless alerts, alert fatigue, or wants a CI check for rule files.
license: MIT
compatibility: Python 3.8+ standard library only (PyYAML is used if installed). Offline; never queries Prometheus. promtool is optional for a syntax check.
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# Prometheus alert rules review

Make every alert actionable: it fires for a real symptom, waits long enough to ignore
blips, routes by severity and tells the responder what to do. The linter catches the
mechanical problems; you judge whether each alert should exist at all.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- A rules file (`groups:` / `rules:` / `alert:` / `record:`), a `PrometheusRule` manifest or
  `curl .../api/v1/rules` output is shared
- "Review my alerts", "why does this alert flap", "we get paged for nothing", "write an alert for X"
- Adding a CI gate for rule files in a GitOps repository

## When not to use

- Debugging one query's result or performance: `promql-helper`
- Choosing SLO targets or burn-rate alerts from scratch: `slo-error-budget` (it generates rules
  this linter accepts)
- Alertmanager routing trees, inhibition and receivers: review those by hand; this skill only
  checks the labels the routes depend on

## Workflow

1. **Collect the rules.** Files in the repo, or from a running server (the user runs it):
   `curl -s http://prometheus:9090/api/v1/rules > rules.json`. For kube-prometheus-stack use
   the `PrometheusRule` YAML. Ask for the scrape interval and global `evaluation_interval` if
   they are not the defaults (15s-30s scrape, 1m evaluation).
2. **Run the linter (read-only).**
   ```bash
   python3 scripts/alert_rules_lint.py rules/                      # all .yml/.yaml/.json below
   python3 scripts/alert_rules_lint.py alerts.yml --json
   python3 scripts/alert_rules_lint.py alerts.yml --eval-interval 30s --min-rate-window 2m
   python3 scripts/alert_rules_lint.py alerts.yml --severities critical,warning,info --fail-on high
   ```
   Exit 1 = findings at or above `--fail-on` (default `medium`), 2 = unreadable file. Without
   PyYAML a built-in parser handles normal rule files; anchors/aliases need PyYAML or JSON.
   If `promtool` is installed, also run `promtool check rules alerts.yml` for full PromQL parsing.
3. **Triage in this order** (each check explained in [references/checks.md](references/checks.md)):
   1. Broken rules: `expr.unbalanced`, `duration.invalid`, `rule.invalid_name`,
      `record.has_for`, `group.duplicate_name`. Prometheus refuses to load the file.
   2. Noise: `alert.value_in_labels`, `alert.missing_for`, `expr.no_threshold`,
      `expr.short_rate_window`, `expr.irate_in_alert`.
   3. Cost: `expr.high_cardinality_by`, `alert.high_cardinality_label`.
   4. Routing and context: `alert.missing_severity`, `alert.unknown_severity`,
      `alert.missing_runbook`, `alert.missing_summary`.
4. **Judge each alert** against [references/alerting-guidelines.md](references/alerting-guidelines.md):
   is it a user-facing symptom (errors, latency, saturation that will hurt soon)? Would the
   responder act right now? If not, downgrade to a ticket-level warning, turn it into a
   dashboard panel, or delete it. Prefer SLO burn-rate alerts over many threshold alerts.
5. **Propose the rewrite** as a full corrected YAML block per rule (keep names stable unless
   renaming is the fix, since silences and routes match on `alertname`). Show the diff and
   wait for confirmation before editing files.
6. **Re-run the linter** and `promtool check rules` and report before/after counts.

## Output

```
Prometheus rules: alerts.yml - 4 high, 7 medium, 12 low

HIGH  HighLatency: label 'value' uses {{ $value }} -> every evaluation creates a new alert
      fix: move it to annotations.description
HIGH  'Disk Full' is not a valid alert name -> DiskAlmostFull
MED   HighLatency: no 'for' -> for: 10m; rate(...[30s]) too short -> [5m]
MED   ErrorsPerUser: sum by (user_id) -> one series per user; alert on the total error ratio
...
Rewritten rules (YAML), then: "Run promtool check rules alerts.yml; reload Prometheus."
```
