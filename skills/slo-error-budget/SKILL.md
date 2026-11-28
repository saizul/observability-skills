---
name: slo-error-budget
description: Define SLIs and SLOs and do the error budget maths with a calculator script - allowed downtime and failed requests per window, budget consumed and remaining from good/total counts, burn rate and time to exhaustion, the nines table, and generation of Prometheus recording and multiwindow multi-burn-rate alerting rules (Google SRE workbook 14.4x/6x/3x/1x) for availability or latency SLIs. Use when the user asks what 99.9% means in minutes, how much error budget is left, whether an incident blew the SLO, how to pick SLO targets or SLIs, how to alert on SLOs or burn rate, or wants an error budget policy.
license: MIT
compatibility: Python 3.8+ standard library only. Pure arithmetic and text generation; offline.
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# SLO and error budget

Turn "the service should be reliable" into a number users would notice, a budget the team
can spend, and alerts that page only when that budget is in danger. Do the maths with the
script, never in your head.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- "What does 99.95% allow per month?", "how much budget is left?", "did this outage break our SLO?"
- Designing SLIs/SLOs for a new service, or replacing threshold alerts with SLO alerts
- Writing an error budget policy or a reliability review

## When not to use

- Writing arbitrary PromQL: `promql-helper`
- Reviewing existing alert rules: `prometheus-alert-rules` (run it on the generated rules too)
- Uptime probes and synthetic checks: `uptime-synthetic-checks`

## Workflow

1. **Pick the SLI from the user's journey**, not from what is easy to measure. Use
   [references/choosing-slis.md](references/choosing-slis.md): availability (good/valid
   requests), latency (share faster than a threshold), freshness, correctness. Write it as a
   ratio of two counters and name the exact metrics and label filters (exclude health checks
   and 4xx caused by clients).
2. **Choose target and window.** Default window 30d (or 28d/4w for weekday alignment). Start
   from current performance: ask for the last 30 days of the SLI; set the target slightly
   below it, never 100%. Show what it means:
   ```bash
   python3 scripts/slo_calc.py table --window 30d
   python3 scripts/slo_calc.py budget --slo 99.9 --window 30d --total 120000000
   ```
3. **Check status after an incident or for a review.**
   ```bash
   python3 scripts/slo_calc.py status --slo 99.9 --good 99871234 --total 99950000 --window 30d --elapsed 12d
   ```
   Exit 1 when the budget is fully spent. Report SLI, budget consumed, burn rate and
   projected end-of-window consumption.
4. **Generate the alert rules.**
   ```bash
   python3 scripts/slo_calc.py alerts --name checkout-api --slo 99.9 \
     --metric http_requests_total --selector 'job="checkout"' --error-selector 'code=~"5.."' \
     --runbook-url https://example.com/runbooks/checkout-slo > checkout-slo.rules.yml
   python3 scripts/slo_calc.py alerts --name search-latency --slo 99 --sli latency \
     --metric http_request_duration_seconds --selector 'job="search"' --le 0.5
   ```
   The output has recording rules for 5m/30m/1h/2h/6h/1d/3d error ratios and four alerts
   (2% budget in 1h and 5% in 6h page; 10% in 1d and 3d open tickets), each requiring both a
   long and a short window. Details in [references/burn-rate-alerts.md](references/burn-rate-alerts.md).
   Run `prometheus-alert-rules` (or `promtool check rules`) on the file before shipping it.
   Adjust severities to the user's Alertmanager routes.
5. **Agree the error budget policy.** Offer the template in
   [references/burn-rate-alerts.md](references/burn-rate-alerts.md#error-budget-policy) (what
   happens at 50%, 75%, 100% consumed). The policy is a team decision; draft, do not decide.
6. **Dashboards.** Suggest four panels: SLI over the window, budget remaining, burn rate
   (1h and 6h) and the error ratio recording rules. Queries are in `promql-helper`.

## Output

```
SLO: checkout-api availability 99.9% over 30d (budget 0.1% = 43m 12s or 120,000 failed requests)
Status day 12: SLI 99.871%, budget consumed 129% -> SLO violated; burn rate 3.2x
Alerts: checkout-slo.rules.yml (7 recording, 4 alerting rules; lint: 0 findings)
Next: error budget policy says feature freeze for checkout until budget recovers. Confirm?
```
