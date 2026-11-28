# Designing external checks

## What to probe

- **The page users load**, with a keyword assertion: a 200 with "Service unavailable" in
  the body is an outage. Choose text that only renders when the app and its database work.
- **A deep health endpoint** for APIs (`/healthz?deep=1` checking DB, cache, queue), but
  make it cheap and unauthenticated or with a dedicated read-only token stored in the
  monitoring system's secret store, never in the plan file.
- **Redirects**: one check that `http://` returns 301/308 to `https://`.
- **Certificates**: expiry at 14-21 days gives two renewal attempts for 90-day certificates.
- **DNS**: resolve each critical name through a public resolver; expired domains and broken
  delegations look like total outages.
- **Mail**: TCP connect to 25/465/587/993 (STARTTLS or TLS), not sending real mail.

## How often and from where

- 30-60s for user-facing endpoints, 5m for secondary ones; every probe costs the target little,
  but every region multiplies it.
- At least 2, preferably 3 regions. Alert when the majority fails
  (`count(probe_success{check="x"} == 0) >= 2` across regions), or after 2-3 consecutive
  failures from one region.
- Timeout below the interval and below the user's patience (10s), so slow responses fail.

## Alerting

- One alert per check, labelled with `check` and `severity`; route by owner.
- Combine with internal SLO alerts: external checks detect total outages fast, SLO burn-rate
  alerts detect partial failures.
- Add the check to the status page component it represents.

## Things that look like outages but are not

- The probe location's own network problems (hence several regions).
- Rate limiting or WAF rules blocking the probe: allowlist the probe IPs or user agent.
- Maintenance windows: silence by `check` label, do not delete the check.
