# Choosing SLIs

An SLI is `good events / valid events` over a window, measured as close to the user as
possible (load balancer or client > service > host).

| Service type | SLI | Good event | Valid events |
| --- | --- | --- | --- |
| Request/response API | Availability | non-5xx response (and not a timeout) | all requests except health checks and synthetic traffic |
| Request/response API | Latency | response faster than the threshold (e.g. 300ms) | successful requests |
| Web frontend | Page load | LCP under 2.5s (RUM) | page views |
| Queue consumer / pipeline | Freshness | data processed within N minutes of arrival | all records |
| Batch job | Success | run finished on time and correct | scheduled runs |
| Storage | Durability | object readable | objects written |

## Rules of thumb

- **Few SLIs.** One availability and one latency SLI per user-facing journey (checkout,
  login, search) beats twenty per-microservice SLOs.
- **Exclude what users did not cause to fail.** 4xx are usually the client's fault (but 429
  from your rate limiter is yours). Do not count health checks.
- **Latency SLI needs a bucket at the threshold.** With classic histograms, add
  `le="0.3"` to the bucket list if the SLO is 300ms.
- **Targets come from data.** Look at the last 30-90 days. If you are at 99.95%, a 99.9%
  SLO leaves room; 99.99% would be violated on day one.
- **Each nine costs 10x.** 99.9% allows 43 minutes a month, 99.99% allows 4 minutes: that
  rules out manual recovery. Check the dependencies' SLOs; you cannot beat the product of
  your critical dependencies.
- **Windows.** Rolling 28 or 30 days for alerting and engineering decisions; calendar
  month or quarter for reporting and contracts (SLA, usually looser than the SLO).

## SLO document template

```markdown
## SLO: <journey> <availability|latency>
- SLI: <good> / <valid>, measured at <where>; PromQL: `<expr>`
- Target: 99.9% over a rolling 30 days (error budget 0.1% = 43m 12s)
- Owner: <team>; consumers: <who relies on it>
- Exclusions: <health checks, planned maintenance announced 5 days ahead, ...>
- Alerting: multiwindow burn rate (slo_calc.py alerts); page on 2%/1h and 5%/6h
- Review: monthly, with budget consumption and top incidents
```
