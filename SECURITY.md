# Security Policy

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.x | yes |

## What counts as a vulnerability

These skills are run by AI agents against real monitoring setups, so unsafe guidance is
treated like a code vulnerability:

- A script that prints a secret value (API keys, bearer tokens, passwords in collector
  configs, tokens in log lines) instead of only its location or a redacted form
- A script that makes network calls, sends probes, or writes outside the output it was asked for
- Command or code injection: crafted rule files, dashboards, configs or log lines that make a
  script execute something
- A `SKILL.md` workflow that tells the agent to reload, reconfigure or delete monitoring
  infrastructure, or to publish incident data, without asking the user first
- Advice that is wrong in a way that leaves users exposed, e.g. recommending
  `insecure_skip_verify` or alert configurations that silently stop paging

A check that misses a problem (false negative) is a normal bug: please open an issue.

## Reporting

Please **do not** open a public issue. Use
[GitHub private vulnerability reporting](https://github.com/saizul/observability-skills/security/advisories/new)
with the affected skill, version, impact and steps to reproduce. Remove real hostnames,
logs, tokens and customer data from examples.

You will get an answer within 5 working days. Fixes are released as soon as possible and
credited in the changelog unless you prefer otherwise.

Vulnerabilities in Prometheus, Grafana, OpenTelemetry or other tools should go to those projects.
