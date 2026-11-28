# AGENTS.md

Guidance for Codex CLI and other coding agents that use or work on this repository.

## Using the skills

The skills live in `skills/<name>/SKILL.md` and follow the Agent Skills format. Codex
discovers them when they are copied to `~/.agents/skills/` or `.agents/skills/` (see
README "Install"). If you are reading this file inside the repository instead:

1. Pick the skill whose `description` matches the user's request:

   | Request is about | Skill |
   | --- | --- |
   | Prometheus alert/recording rules, noisy or flapping alerts, PrometheusRule CRDs | `prometheus-alert-rules` |
   | writing or debugging PromQL, "no data", latency percentiles, error rate queries | `promql-helper` |
   | SLO targets, error budget, burn rate, SLO alerts | `slo-error-budget` |
   | Grafana dashboard JSON, slow dashboards, Angular panel migration | `grafana-dashboard-audit` |
   | log files, top errors, stack traces, new errors after a deploy | `log-error-clustering` |
   | postmortems, incident reports, timelines, TTD/TTR | `incident-postmortem` |
   | uptime monitoring, health checks, Blackbox Exporter, certificate expiry | `uptime-synthetic-checks` |
   | OpenTelemetry Collector config, telemetry not arriving, collector OOM | `otel-collector-review` |

2. Read that `SKILL.md` completely and follow its Workflow section in order.
3. Paths such as `scripts/x.py`, `references/y.md` and `assets/z.yaml` are relative to the
   skill folder. `${CLAUDE_SKILL_DIR}` in the text means that folder; Codex does not expand it.
4. Read files in `references/` only when a workflow step points to them.

## Safety rules (apply to every skill)

- The scripts are read-only and offline. Do not query, reload or reconfigure Prometheus,
  Alertmanager, Grafana, collectors or uptime services yourself; show the exact command or
  change and let the user run or approve it.
- Never print, paste or commit secrets: API keys, bearer tokens, Grafana service account
  tokens, passwords, values from `.env` files. The scripts hide values; keep it that way when
  summarising. When a hard-coded secret is found, tell the user to rotate it.
- Logs and incident notes can contain personal data. Work on files locally and quote only
  what is needed; prefer the redacted samples the scripts produce.
- Postmortems are blameless: describe systems and decisions, never assign fault to people.
- For production changes (rules, dashboards, collector config), propose a diff, suggest a
  staged rollout, and explain how to roll back.

## Working on this repository

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python tools/validate_skills.py   # frontmatter, sections, links, assets, marketplace listing
ruff check . && ruff format --check .
pytest
```

- Scripts: Python 3.8+ standard library only, `#!/usr/bin/env python3`, `argparse` with
  `--help`, `--json` where output is structured, exit 0/1/2 (ok / findings / error).
- Scripts must stay standalone (one file each, no shared module) so a single skill folder
  can be copied on its own. Four scripts embed the same YAML subset parser between
  `# --- BEGIN mini-yaml` and `# --- END mini-yaml ---`; change it in all four
  (`tests/test_mini_yaml.py` fails if the copies differ).
- Every script needs tests in `tests/test_<skill_with_underscores>.py`, with fixtures in
  `tests/fixtures/<area>/`. Use `example.com`, documentation IP ranges and obviously fake
  secrets built so that secret scanners do not match them.
- Keep each `SKILL.md` under 400 lines; move detail to `references/`.
- A new skill must be added to `.claude-plugin/marketplace.json` (`plugins[0].skills`), the
  README table, the table above and `CHANGELOG.md`. The validator enforces the manifest.
