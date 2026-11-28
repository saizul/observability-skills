---
name: uptime-synthetic-checks
description: Plan uptime monitoring and synthetic checks (HTTP, TCP, ICMP, DNS) as a reviewable YAML/JSON plan, lint it with a script and generate Prometheus Blackbox Exporter config from it - modules, scrape configs and alert rules for endpoint down and TLS certificate expiry. The linter flags timeouts longer than the interval, single-region probes, alerting on the first failure, slow detection compared with the SLO's error budget, status-only checks without a content assertion, missing TLS expiry checks, plain HTTP, POST checks that create data, internal hosts probed from public locations, duplicate names and missing owners or runbooks. Use when the user wants to set up uptime monitoring, health checks, synthetic monitoring, blackbox exporter, status page checks or certificate expiry alerts, or asks what to monitor from outside, how often, and from where.
license: MIT
compatibility: Python 3.8+ standard library only (PyYAML optional). Generates config; never sends a probe.
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# Uptime and synthetic checks

Outside-in checks catch what internal metrics miss: DNS, TLS, CDN, load balancer and
"the whole site is down". Plan them like code: one file listing every check, reviewed,
then turned into config.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- "Set up uptime monitoring for our site/API", "alert me before the certificate expires"
- Configuring Prometheus Blackbox Exporter, or reviewing checks in a hosted uptime tool
- Deciding intervals, regions and alert thresholds for external checks

## When not to use

- Internal service metrics and SLO alerts: `slo-error-budget`, `prometheus-alert-rules`
- Multi-step browser journeys (login, checkout) need a browser-based tool (Playwright with
  a scheduler, Grafana Synthetic Monitoring scripted checks, Checkly); use this skill for the
  plan and the simple HTTP/TCP/DNS checks

## Workflow

1. **List what users depend on**: main site, API health, login, critical third-party
   endpoints, mail (SMTP/IMAP ports), DNS for each zone. For each, ask the owner and the
   SLO. Start from [assets/uptime-plan.example.yaml](assets/uptime-plan.example.yaml); the
   format is in [references/plan-format.md](references/plan-format.md).
2. **Design each check** with [references/check-design.md](references/check-design.md):
   a health endpoint that touches real dependencies, a keyword only the healthy page
   contains, 2-3 regions, 30-60s interval, timeout well below the interval, alert after 2-3
   failures, TLS expiry 14+ days. Internal targets need a private probe (regions starting
   with `private`).
3. **Lint the plan.**
   ```bash
   python3 scripts/uptime_plan.py lint uptime-plan.yaml
   python3 scripts/uptime_plan.py lint uptime-plan.yaml --json --fail-on high
   ```
   Exit 1 = findings at or above `--fail-on` (default `medium`), 2 = invalid plan.
4. **Generate config** (for Blackbox Exporter users):
   ```bash
   python3 scripts/uptime_plan.py blackbox uptime-plan.yaml                     # all three parts
   python3 scripts/uptime_plan.py blackbox uptime-plan.yaml --section modules > blackbox.yml
   python3 scripts/uptime_plan.py blackbox uptime-plan.yaml --section scrape    # paste into prometheus.yml
   python3 scripts/uptime_plan.py blackbox uptime-plan.yaml --section rules > uptime-rules.yml
   ```
   Then: `blackbox_exporter --config.check` (or `promtool check config` / `check rules`) and
   reload. For hosted tools (UptimeRobot, Better Stack, Grafana Synthetic Monitoring,
   Pingdom), translate the plan field by field; ask before creating anything in their account.
5. **Verify** with one manual probe per module, run by the user:
   `curl -s 'http://blackbox-exporter:9115/probe?module=homepage&target=https://www.example.com/&debug=true'`.
   Confirm `probe_success 1`, then break one check on purpose (wrong keyword) and confirm
   the alert path works end to end.

## Output

```
Uptime plan: 6 checks - 1 high, 3 medium, 4 low
HIGH  shop: timeout 30s >= interval 30s -> timeout 10s
MED   shop: probed from 1 region -> eu-west, us-east, ap-south; alert when 2 of 3 fail
MED   cart: POST every 10m creates data -> GET /healthz
MED   grafana.internal from public regions -> private probe
Generated: blackbox.yml (6 modules), scrape_configs (6 jobs), uptime-rules.yml (6 + 4 TLS alerts)
```
