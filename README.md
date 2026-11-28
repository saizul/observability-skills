# observability-skills

[![CI](https://github.com/saizul/observability-skills/actions/workflows/ci.yml/badge.svg)](https://github.com/saizul/observability-skills/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/saizul/observability-skills?sort=semver)](https://github.com/saizul/observability-skills/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Stars](https://img.shields.io/github/stars/saizul/observability-skills?style=social)](https://github.com/saizul/observability-skills/stargazers)

**Agent Skills that help Claude Code and Codex monitor production systems properly: Prometheus alerts and PromQL, SLOs and error budgets, Grafana dashboards, logs, postmortems, uptime checks and OpenTelemetry, backed by tested scripts instead of guesswork.**

Eight skills for the observability work every team repeats: reviewing alert rules that page
for nothing, fixing PromQL that returns no data, turning "99.9%" into minutes and burn-rate
alerts, cleaning up dashboards before Grafana 12, finding the five real problems in ten
thousand error lines, writing blameless postmortems, planning uptime checks and reviewing
OpenTelemetry Collector configs. Every skill ships a standard-library-only Python script.

- **Deterministic checks.** Linters parse rule files, dashboards, collector configs and logs
  and report findings with locations, as text or JSON, with CI-friendly exit codes.
- **Safe by default.** Scripts are read-only and offline: they never query Prometheus, call
  Grafana, send probes or upload logs. Secret values (API keys, tokens, passwords) are
  never printed, only where they are.
- **No dependencies.** Python 3.8+ standard library. YAML is read with PyYAML when installed
  and a built-in parser otherwise (or pass JSON).
- **Tested.** 200+ tests on realistic fixtures (rule files, PrometheusRule CRDs, dashboards,
  JSON/logfmt/plain logs, collector configs), run on Python 3.11-3.13 in CI. Generated
  output (burn-rate rules, Blackbox Exporter alerts, the PromQL query library) is checked by
  the other linters.

## Skills

| Skill | What it does | Try asking |
| --- | --- | --- |
| [prometheus-alert-rules](skills/prometheus-alert-rules/SKILL.md) | Lints rule files, CRDs and `/api/v1/rules`: missing `for`, severity, summary and runbook, `$value` in labels, high-cardinality labels, no threshold, short rate windows, invalid names and durations | "Review our alerts.yml, we get paged for nothing" |
| [promql-helper](skills/promql-helper/SKILL.md) | Query library (RED, USE, SLIs, Kubernetes) and a checker for `histogram_quantile` without `le`, `rate(sum())`, raw counters, typos, label-set mismatches in divisions, expensive subqueries | "p99 latency per route in Grafana returns nothing - why?" |
| [slo-error-budget](skills/slo-error-budget/SKILL.md) | SLI/SLO design, budget and burn-rate maths, and generated multiwindow multi-burn-rate Prometheus rules for availability and latency | "What does 99.95% allow per month, and alert me on burn rate" |
| [grafana-dashboard-audit](skills/grafana-dashboard-audit/SKILL.md) | Audits dashboard JSON: hard-coded datasources, Angular panels removed in Grafana 12, missing units, undefined/unused variables, 5s refresh, counters without rate() | "Clean up these dashboards before we upgrade Grafana" |
| [log-error-clustering](skills/log-error-clustering/SKILL.md) | Parses JSON/logfmt/plain logs, joins stack traces, clusters errors into templates with counts and redacted samples, shows clusters new since a baseline | "What is failing in these logs since the deploy?" |
| [incident-postmortem](skills/incident-postmortem/SKILL.md) | Turns raw notes into a timeline with TTD/TTA/TTM/TTR, flags missing or out-of-order milestones, drafts a blameless postmortem with action items | "Write the postmortem for yesterday's checkout outage" |
| [uptime-synthetic-checks](skills/uptime-synthetic-checks/SKILL.md) | Uptime plan linter (timeouts, regions, detection vs SLO, content and TLS checks) and Blackbox Exporter modules, scrape configs and alerts | "Set up uptime and certificate monitoring for our API" |
| [otel-collector-review](skills/otel-collector-review/SKILL.md) | Collector config linter: undefined/unused components, one-sided connectors, memory_limiter and batch order, TLS, hard-coded keys, disabled retries; production baseline config | "Why are traces not reaching Tempo? Here is our collector config" |

## Install

### Claude Code: plugin marketplace (recommended)

```text
/plugin marketplace add saizul/observability-skills
/plugin install observability-skills@observability-skills
```

Or from your shell:

```bash
claude plugin marketplace add saizul/observability-skills
claude plugin install observability-skills@observability-skills
```

Plugin skills are namespaced, e.g. `/observability-skills:promql-helper`. Claude also picks
them up automatically when your request matches a skill's description. Update later with
`/plugin marketplace update observability-skills`.

### Claude Code: copy the skills

```bash
git clone https://github.com/saizul/observability-skills.git
# all projects (personal skills)
mkdir -p ~/.claude/skills && cp -r observability-skills/skills/* ~/.claude/skills/
# or just one project
mkdir -p .claude/skills && cp -r observability-skills/skills/prometheus-alert-rules .claude/skills/
```

Each release also has one zip per skill and an all-skills zip under
[Releases](https://github.com/saizul/observability-skills/releases).

### Codex CLI

Codex reads skills from `~/.agents/skills` (all repositories) and `.agents/skills` in a
repository (from the current directory up to the repository root):

```bash
git clone https://github.com/saizul/observability-skills.git
mkdir -p ~/.agents/skills && cp -r observability-skills/skills/* ~/.agents/skills/
# or per repository
mkdir -p .agents/skills && cp -r observability-skills/skills/promql-helper .agents/skills/
```

Codex also ships a `$skill-installer` skill that can install skills from a GitHub
repository; ask it to install from `saizul/observability-skills`. Skill locations and the
installer are described in the [Codex skills documentation](https://developers.openai.com/codex/skills);
check it if your Codex version behaves differently. [AGENTS.md](AGENTS.md) explains how
Codex and other agents should use these skills.

### Any other agent

The skills follow the open [Agent Skills format](https://agentskills.io/specification):
a folder with `SKILL.md` (YAML frontmatter + instructions), `scripts/`, `references/` and
`assets/`. Point your agent at the folder, or run the scripts yourself; every script has `--help`.

## Usage examples

```text
> Here is monitoring/rules/. Why do we get woken up for nothing?
  (Runs alert_rules_lint.py: 6 alerts without `for`, one with {{ $value }} in a label that
   re-fires every minute, two CPU alerts with no user impact. Rewrites them and suggests
   replacing four threshold alerts with one SLO burn-rate alert.)

> Our checkout SLO is 99.9%. We had 1,870 failed requests out of 1.4M this month, 12 days in.
  (slo_calc.py status: budget 134% consumed, burn rate 3.3x, SLO violated; then generates
   burn-rate rules with slo_calc.py alerts and lints them.)

> kubectl logs deploy/worker --since=2h | what is going on?
  (log_cluster.py: 3 clusters, the biggest a ValueError in worker.py:77 that started at
   14:03, right after the deploy, with redacted samples and the next steps.)
```

Run the scripts directly too:

```bash
python3 skills/prometheus-alert-rules/scripts/alert_rules_lint.py rules/ --fail-on high
python3 skills/promql-helper/scripts/promql_check.py -e 'histogram_quantile(0.99, sum(rate(x_bucket[5m])))'
python3 skills/promql-helper/scripts/promql_check.py dashboards/ rules/ --json
python3 skills/slo-error-budget/scripts/slo_calc.py budget --slo 99.95 --window 30d
python3 skills/slo-error-budget/scripts/slo_calc.py alerts --name api --slo 99.9 --metric http_requests_total
python3 skills/grafana-dashboard-audit/scripts/dashboard_audit.py dashboards/
python3 skills/log-error-clustering/scripts/log_cluster.py app.log --baseline before.json
python3 skills/incident-postmortem/scripts/postmortem_timeline.py notes.txt --template > postmortem.md
python3 skills/uptime-synthetic-checks/scripts/uptime_plan.py blackbox uptime-plan.yaml
python3 skills/otel-collector-review/scripts/otelcol_lint.py otel-config.yaml
```

## How skills work

At startup the agent loads only each skill's `name` and `description` (about 100 tokens
each). When your request matches a description, it reads that skill's `SKILL.md`: the
workflow, decision points and safety rules. Longer material lives in `references/` and is
read only when a step needs it; `assets/` holds files to copy (an uptime plan, a collector
baseline). Scripts run as normal commands, so their output is exact and repeatable.

```
skills/<skill-name>/
  SKILL.md          frontmatter (name, description) + workflow
  scripts/          standalone Python 3 helpers (stdlib only, --help, --json)
  references/       checks, guides, query libraries
  assets/           files to copy (example plan, baseline config)
```

## FAQ

**Do the scripts connect to Prometheus, Grafana or my collector?**
No. They read files you export (rule files, `/api/v1/rules` JSON, dashboard JSON, configs,
logs). Each skill tells the agent which read-only command produces that file, and the user
runs it.

**Do I need PyYAML?**
No. A built-in parser handles the YAML used in rule files and collector configs. Anchors,
aliases and tags need PyYAML (`pip install pyyaml`), or convert to JSON.

**Does this replace promtool or `otelcol validate`?**
No, it complements them. Those check syntax with the real parser; these skills check
whether the configuration is a good idea (noise, cost, safety, data loss). The skills ask the
agent to run both when the tools are available.

**Mimir, Thanos, VictoriaMetrics, Grafana Cloud?**
Yes for anything that speaks PromQL and Prometheus rule files. Vendor-specific extensions
(MetricsQL functions, for example) may be reported as unknown functions; use `--ignore function.unknown`.

**Can I use the linters in CI?**
Yes: every linter exits 1 when findings reach `--fail-on` and supports `--json`.

## Roadmap

Ideas for new skills (great first contributions; see [CONTRIBUTING.md](CONTRIBUTING.md)):

- `alertmanager-config-review` - routing tree, inhibit rules, receivers without matchers, grouping
- `loki-logql-helper` - LogQL query library and checker (label cardinality, line filters before parsers)
- `prometheus-cardinality-audit` - top series by metric and label from `/api/v1/status/tsdb` output
- `tracing-instrumentation-review` - span naming, attributes and sampling in OpenTelemetry SDK setup
- `kubernetes-monitoring-baseline` - kube-prometheus-stack values review and missing alerts
- `runbook-writer` - runbook template linked from alerts, generated from rule annotations
- `oncall-health-report` - pages per week, off-hours pages, top noisy alerts from an export
- `synthetic-browser-checks` - Playwright journeys for login/checkout with stable selectors

## Contributing

Contributions are welcome: new checks, new skills, fixtures from real setups (redacted),
fixes and better docs. Read [CONTRIBUTING.md](CONTRIBUTING.md) for the skill template, the
quality bar and how to run the validator and tests:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python tools/validate_skills.py && ruff check . && ruff format --check . && pytest
```

Please follow the [Code of Conduct](CODE_OF_CONDUCT.md) and report security issues
privately as described in [SECURITY.md](SECURITY.md).

Prometheus, Grafana, OpenTelemetry and other names are trademarks of their owners. This
project is independent and not affiliated with them.

## License

[MIT](LICENSE) (c) Saizul Amin
