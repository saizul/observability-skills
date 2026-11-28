---
name: grafana-dashboard-audit
description: Audit Grafana dashboard JSON with a deterministic script and improve it - hard-coded datasource UIDs or names instead of a datasource variable, deprecated Angular panels (graph, singlestat, table-old, piechart and worldmap plugins) that stop working in Grafana 12, panels without title or unit, duplicate panel ids, auto-refresh under 30s, too many panels, undefined and unused template variables, multi-value variables without a custom All value, counters graphed without rate(), fixed rate windows instead of $__rate_interval, old schemaVersion and missing uid. Works on UI exports, /api/dashboards responses and provisioning folders. Use when the user shares a dashboard JSON, asks to clean up, review, migrate or speed up Grafana dashboards, prepares dashboards for another Grafana instance or for Git provisioning, or upgrades to Grafana 11/12.
license: MIT
compatibility: Python 3.8+ standard library only. Offline; never calls the Grafana API.
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# Grafana dashboard audit

A good dashboard answers one question for one audience, loads fast and works in every
environment it is imported into. The script finds the portability and performance problems;
you review the story the dashboard tells.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- A dashboard `.json` is shared, or a folder of provisioned dashboards
- "Review this dashboard", "the dashboard is slow", "panels say 'Panel plugin not found'"
- Before moving dashboards to another Grafana, to Git provisioning, or upgrading to Grafana 12

## When not to use

- A single PromQL query is wrong: `promql-helper` (it can also read the dashboard JSON)
- Alert rules: `prometheus-alert-rules`
- Building an SLO dashboard from scratch: start from `slo-error-budget`, then audit the result

## Workflow

1. **Get the JSON.** UI: Dashboard > Share/Export > Export as JSON (tick "Export for sharing
   externally" only if it will be imported elsewhere; that adds `__inputs`). API (the user
   runs it): `curl -H "Authorization: Bearer $GRAFANA_TOKEN" https://grafana.example.com/api/dashboards/uid/<uid>`.
   Never ask the user to paste the token.
2. **Run the audit (read-only).**
   ```bash
   python3 scripts/dashboard_audit.py dashboard.json
   python3 scripts/dashboard_audit.py dashboards/ --json
   python3 scripts/dashboard_audit.py dashboards/ --fail-on high --ignore panel.no_unit
   python3 scripts/dashboard_audit.py d.json --max-panels 40 --min-refresh 1m --flag-time-refresh
   ```
   Exit 1 = findings at or above `--fail-on` (default `medium`), 2 = unreadable input.
3. **Triage** (each check explained in [references/checks.md](references/checks.md)):
   1. Breaks soon: `panel.deprecated_type` (Angular removed in Grafana 12),
      `variable.undefined`, `panel.duplicate_id`.
   2. Breaks elsewhere: `datasource.hardcoded`, `dashboard.no_uid`.
   3. Load on the data source: `dashboard.refresh_too_fast`, `dashboard.too_many_panels`,
      `variable.all_without_custom_value`, `query.fixed_rate_window`.
   4. Wrong numbers: `query.counter_without_rate`.
   5. Readability: `panel.no_unit`, `panel.no_title`, unused variables, tags.
4. **Review the design** with [references/dashboard-design.md](references/dashboard-design.md):
   one audience, top row answers "is it healthy?", RED/USE layout, consistent units and
   colours, links to runbooks and drill-down dashboards. Also run `promql_check.py` from
   `promql-helper` on the dashboard file for query-level problems.
5. **Propose changes** as a list, or as an edited JSON that keeps `uid`, panel `id`s and
   `gridPos` unless changing them is the fix. Deprecated panels: prefer opening the dashboard
   in Grafana 10/11 and using the built-in "Migrate" button, since it maps options correctly;
   edit JSON by hand only for simple cases. Do not push to the Grafana API unless asked.
6. **Re-run the audit** and report before/after counts.

## Output

```
Grafana audit: "API (old)" - 0 high, 9 medium, 10 low

MED  3 Angular panels (graph, singlestat, grafana-piechart-panel) -> migrate before Grafana 12
MED  datasource 'P1809F7CD0C75ACF3' hard-coded in 2 panels -> add $datasource variable
MED  refresh 5s -> 1m (12 viewers x 9 queries every 5s = 22 queries/s on Prometheus)
MED  "Requests" graphs http_requests_total without rate() -> sum(rate(...[$__rate_interval]))
LOW  no units on 3 panels; $instance 'All' without custom all value (.*)
Edited JSON attached; import with "Overwrite" or commit it to the provisioning folder.
```
