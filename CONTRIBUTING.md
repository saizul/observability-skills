# Contributing to observability-skills

Thank you for helping! New checks, new skills, fixes, fixtures from real setups (redacted)
and clearer docs are all welcome.

- [Ways to contribute](#ways-to-contribute)
- [Good first issues](#good-first-issues)
- [Development setup](#development-setup)
- [Repository layout](#repository-layout)
- [Write a new skill](#write-a-new-skill)
- [Quality bar](#quality-bar)
- [Pull request process](#pull-request-process)

## Ways to contribute

| Size | Idea |
| --- | --- |
| 10 minutes | Fix a typo, clarify a workflow step, add a query to the PromQL library |
| 30 minutes | Add a fixture (rule file, dashboard, log, collector config) that shows a false positive or a missed finding |
| 1-2 hours | Add a check to an existing script (see below) |
| Half a day | Write a new skill from the template |

Comment on an issue before you start so nobody else picks the same one.

## Good first issues

Each of these is self-contained and touches one script and its test file.

1. **prometheus-alert-rules: `keep_firing_for` validation.** Report `duration.invalid` for a
   bad `keep_firing_for` value and `info` when a critical alert has `for` but no
   `keep_firing_for` (resolve/fire flapping).
2. **prometheus-alert-rules: `--baseline` file.** Accept a JSON report of accepted findings
   and report only new ones, for gradual adoption in CI.
3. **promql-helper: `absent()` with aggregation.** Flag `absent(sum(x))`, which never
   returns the labels you expect; suggest `absent(x{job="..."})`.
4. **promql-helper: `topk` in alert rules.** When reading rule files, report `topk`/`bottomk`
   in alert expressions (alerts appear and resolve as ranking changes).
5. **slo-error-budget: `--min-rate` guard.** Add an optional minimum request rate condition
   to generated alerts for low-traffic services (see references/burn-rate-alerts.md).
6. **grafana-dashboard-audit: panel descriptions.** Opt-in `--require-descriptions` that
   reports stat/gauge panels without a description.
7. **grafana-dashboard-audit: Loki queries.** Flag LogQL targets without a line filter
   before a parser (`| json` on every line is slow).
8. **log-error-clustering: `--since/--until`.** Filter events by timestamp, so a deploy
   window can be analysed from one long file.
9. **log-error-clustering: CSV output.** `--csv` writing id, level, count, first/last seen
   and template for spreadsheets.
10. **incident-postmortem: Slack export input.** Read a Slack channel export (JSON) and map
    messages to events, keeping only text and timestamps.
11. **uptime-synthetic-checks: region majority alert.** Generate an alternative alert
    `count by (check) (probe_success == 0) >= 2` when a check has 3+ regions.
12. **otel-collector-review: `loadbalancing` for tail sampling.** Report `info` when
    `tail_sampling` is used and the config has no `loadbalancing` exporter tier in front.
13. **New skill: `alertmanager-config-review`** (see the roadmap in the README).

## Development setup

```bash
git clone https://github.com/saizul/observability-skills.git
cd observability-skills
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt

python tools/validate_skills.py   # SKILL.md frontmatter, sections, links, assets, marketplace listing
ruff check . && ruff format --check .
pytest
```

PyYAML is optional; without it, the tests comparing the built-in YAML parser with PyYAML
are skipped and everything else still runs.

To try your changes in Claude Code, either copy a skill to `~/.claude/skills/` or add your
checkout as a local marketplace:

```bash
claude plugin marketplace add ./observability-skills
claude plugin install observability-skills@observability-skills
```

For Codex, copy the skill folder to `~/.agents/skills/`.

## Repository layout

```
.claude-plugin/
  marketplace.json      marketplace + plugin entry listing every skill
  plugin.json           plugin manifest (name, version, author)
skills/<name>/
  SKILL.md              frontmatter + workflow (the part agents read)
  scripts/*.py          standalone helpers, Python 3.8+ stdlib only
  references/*.md       detail loaded on demand
  assets/               example plans and baseline configs
templates/skill/        copy this to start a new skill
tests/
  test_<skill>.py       one test module per skill
  test_mini_yaml.py     the embedded YAML parser (copies must stay identical)
  fixtures/<area>/      rule files, dashboards, logs, incident notes, plans, collector configs
tools/validate_skills.py
```

## Write a new skill

1. Open a "New skill proposal" issue first so we can agree on scope.
2. Copy the template:
   ```bash
   cp -r templates/skill skills/my-skill
   mv skills/my-skill/scripts/your_script.py skills/my-skill/scripts/my_check.py
   ```
3. Edit `SKILL.md`:
   - `name` equals the folder name: lowercase letters, digits, single hyphens, max 64 chars.
   - `description` (max 1024 chars) says **what** it does with concrete keywords and **when**
     to use it, starting the second part with "Use when ...". This text decides whether
     the agent picks the skill, so list the phrases, tools and error messages users type.
   - Required sections: `## When to use`, `## When not to use`, `## Workflow`, `## Output`.
   - Workflow steps are imperative and numbered, with exact commands, decision points and
     the point where the agent must ask before changing anything.
   - Keep it under 400 lines; move tables, snippets and long configs to `references/`.
4. Write the script: `argparse` with a useful `--help`, `--json` output, exit codes
   0 (ok) / 1 (findings) / 2 (error), read-only, no network, never print secret values. If
   it reads YAML, copy the mini-yaml block from an existing script and add the script to
   `YAML_SCRIPTS` in `tests/conftest.py`.
5. Add `tests/test_my_skill.py` with fixtures in `tests/fixtures/`. Cover a bad input, a
   good input with no findings, edge cases and the CLI exit codes.
6. Add the skill to `.claude-plugin/marketplace.json` (`plugins[0].skills`), the README
   skills table, the table in `AGENTS.md`, the bug report dropdown and `CHANGELOG.md`
   under "Unreleased".
7. Run the validator, ruff and pytest.

## Quality bar

- **Grounded in real tools.** Field names, metric names and config keys must match what
  Prometheus, Grafana and the OpenTelemetry Collector actually use. When you add a check,
  add a fixture from a real (redacted) file that shows it.
- **Safety first.** A skill must never tell the agent to reload, reconfigure or delete
  monitoring infrastructure or publish incident data without showing the change and getting
  confirmation.
- **Deterministic where it matters.** If a step is "parse this file and find X", write a
  script and test it instead of relying on the model reading a 2,000-line dashboard.
- **Low false positives.** If a check is often wrong, make it `info` or opt-in, and
  document known false positives in the skill's references.
- **Fake secrets only.** Build test tokens from pieces in test code, or use values that are
  obviously fake, so secret scanners do not match the repository.

## Pull request process

1. Fork, create a branch, make focused commits.
2. Make sure CI passes locally (validator, ruff, pytest).
3. Fill in the pull request template.
4. A maintainer reviews within a few days. Small, focused pull requests are merged fastest.

By contributing you agree that your contributions are licensed under the MIT License.
