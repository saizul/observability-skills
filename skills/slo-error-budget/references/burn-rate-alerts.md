# Burn-rate alerts

Burn rate = how fast the budget is spent relative to "exactly on budget". Burn rate 1 spends
the whole budget in exactly one SLO window; 14.4 spends 2% of a 30-day budget in one hour.

`slo_calc.py alerts` follows the Google SRE workbook (chapter 5, "Alerting on SLOs"):

| Budget spent | Long window | Short window | Burn rate (30d) | Action |
| --- | --- | --- | --- | --- |
| 2% | 1h | 5m | 14.4 | page |
| 5% | 6h | 30m | 6 | page |
| 10% | 1d | 2h | 3 | ticket |
| 10% | 3d | 6h | 1 | ticket |

Burn rate = budget fraction x window / long window, so for a 28-day window the first row is
13.44. The script computes it for any window.

The **long window** decides how much budget must be at risk; the **short window** (1/12 of
the long one) makes the alert stop soon after the problem is fixed. Both must exceed the
threshold (`and`).

Alert expression shape (99.9% SLO, budget 0.001):

```promql
(slo:sli_error:ratio_rate1h{slo="checkout-api"} > (14.4 * 0.001))
and
(slo:sli_error:ratio_rate5m{slo="checkout-api"} > (14.4 * 0.001))
```

## Low traffic

With very few requests one error can exceed a 14.4x burn rate. Options: add a minimum
request rate condition (`and sum(rate(http_requests_total{job="x"}[1h])) > 0.1`), combine
services into one SLO, use synthetic traffic, or use longer windows only.

## Recording rules and cost

The generated recording rules compute each window once per evaluation. The 3d window over a
high-volume counter can be heavy: if needed, compute the 3d ratio from the 5m rule with
`avg_over_time(slo:sli_error:ratio_rate5m[3d])` (slightly different weighting; document it).

## Error budget policy

Template to propose (the team decides):

```markdown
## Error budget policy: <service>
- Budget > 50% left: normal release cadence.
- 25-50% left: risky changes need a rollback plan and a second reviewer.
- < 25% left: only fixes and reliability work ship; postmortem for each incident > 5% budget.
- Exhausted: feature freeze for this service until the 30-day SLI is back above target,
  unless the <director/owner> grants an exception in writing.
- A single incident consuming > 20% of the budget requires a postmortem with action items.
- Budget spent by a dependency outage counts; raise it with the dependency's owners.
```
