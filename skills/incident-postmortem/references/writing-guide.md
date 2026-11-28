# Postmortem writing guide

## Blameless language

| Instead of | Write |
| --- | --- |
| "Alex pushed a bad config" | "A config change with an invalid pool size reached production; validation did not cover this field" |
| "The on-call engineer missed the alert" | "The alert was routed to a low-urgency channel, so it did not page" |
| "Human error" | The condition that made the error easy and its effect large |
| "Should have tested" | "The staging environment does not run the payment provider sandbox, so this path was untested" |

People acted reasonably on the information they had. Ask what information or guard rail was missing.

## Finding contributing factors

Ask "why" from several angles, not one chain:

- **Change**: what changed (deploy, config, traffic, dependency, certificate, data)?
- **Prevention**: which test, review, canary or limit would have stopped it?
- **Detection**: how long until we knew? Who told us (alert, customer, luck)?
- **Mitigation**: what slowed rollback or failover (access, runbook, tooling, unclear owner)?
- **Blast radius**: why did it affect everyone and not one region, tenant or percentage?

## Metrics

| Metric | From | To |
| --- | --- | --- |
| Time to detect (TTD) | impact start | first alert or report |
| Time to acknowledge (TTA) | detection | a human owns it |
| Time to mitigate (TTM) | impact start | user impact stopped (rollback, failover) |
| Time to resolve (TTR) | impact start | root cause fixed / incident closed |

Report per incident; trends (MTTD/MTTR) only make sense across many incidents of similar type.

## Action items that work

Bad: "Improve monitoring". Good: "Add burn-rate alert for checkout availability SLO
(slo_calc.py alerts), owner payments-oncall, due 2026-12-05, TICKET-123".

Bad: "Be more careful with configs". Good: "Validate pool_size range in the config schema
and fail CI on invalid values".

Bad: "Write a runbook". Good: "Runbook section 'checkout 5xx after deploy': rollback
command, dashboard link, owner; linked from the alert's runbook_url".

Types:

- **Prevent**: tests, validation, safer defaults, canaries, limits
- **Detect**: alerts on symptoms/SLOs, synthetic checks, better logs
- **Mitigate**: faster rollback, feature flags, automatic failover, smaller blast radius
- **Process**: on-call routing, access, communication templates

Each item: owner (a person or team), due date, ticket link. Review open items at the next
incident review meeting.

## Severity (example scale; use the user's own)

| Severity | Typical meaning |
| --- | --- |
| SEV1 | Major user-facing outage or data loss; all hands |
| SEV2 | Significant degradation or a key feature down for many users |
| SEV3 | Minor degradation, workaround exists, few users |

## Review meeting

30-60 minutes, within 5 working days. The author walks the timeline; the group challenges
contributing factors and action items, not people. Publish internally after the meeting.
