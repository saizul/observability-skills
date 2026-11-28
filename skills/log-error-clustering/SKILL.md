---
name: log-error-clustering
description: Find what is actually failing in large log files by parsing JSON lines, logfmt and plain text logs (Python, Java, Go, Node/pino, nginx-style), joining multi-line stack traces, and clustering errors into message templates with numbers, UUIDs, IPs, hex ids, timestamps, emails and quoted values masked - with counts, share, first/last seen, exception type and a redacted sample per cluster (tokens, passwords, emails hidden). Compares against a baseline report to show error types that are new since a deploy. Reads files, folders, .gz and stdin, including output of kubectl logs, docker logs, journalctl and Loki exports. Use when the user shares or points to log files, asks what errors are in the logs, why a service is failing, what changed after a deploy, wants the top errors summarised, or needs to triage a noisy log.
license: MIT
compatibility: Python 3.8+ standard library only. Works offline on local files; nothing is uploaded.
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# Log error clustering

Ten thousand error lines are usually five problems. Cluster first, then read the samples
of the biggest and the newest clusters, then go to code, metrics or traces.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- "What errors are in these logs?", "summarise this log", "why is the worker failing?"
- After a deploy: "is anything new failing?"
- A log file, `kubectl logs` / `docker logs` / `journalctl` output or a Loki export is shared

## When not to use

- Writing LogQL alerts or dashboards: use the queries in
  [references/log-sources.md](references/log-sources.md) directly in Grafana/Loki
- Metric-based questions (error rate trends): `promql-helper`
- Writing up an incident: `incident-postmortem` (use the clusters as evidence)

## Workflow

1. **Get the logs to a file** (read-only commands; see
   [references/log-sources.md](references/log-sources.md) for kubectl, docker, journalctl,
   Loki `logcli` and cloud CLIs). Bound the time range (`--since 2h`) and keep the raw
   format; do not pre-filter with grep, the script needs context lines for stack traces.
   Logs often contain personal data: process them locally and do not paste raw logs into chat.
2. **Cluster.**
   ```bash
   python3 scripts/log_cluster.py app.log                       # errors and worse
   python3 scripts/log_cluster.py logs/ --level warn --top 30
   python3 scripts/log_cluster.py app.log.gz --json > after.json
   kubectl logs deploy/checkout --since=2h | python3 scripts/log_cluster.py -
   python3 scripts/log_cluster.py app.log --include-unleveled   # plain logs without levels
   ```
3. **After a deploy, diff against before.**
   ```bash
   python3 scripts/log_cluster.py before.log --json > baseline.json
   python3 scripts/log_cluster.py after.log --baseline baseline.json   # exit 1 = new clusters
   ```
   Clusters are identified by level + exception type + template, so the same error with
   different ids matches across runs.
4. **Interpret.** For the top clusters by count and every `NEW` cluster:
   - Read the sample and stack trace; name the failing component and the likely cause.
   - Check first/last seen: one burst (incident) or steady background (known noise)?
   - Group clusters that are one root cause (a DB timeout causing three downstream errors).
   - Say what you cannot tell from logs alone and which metric/trace would confirm it.
5. **Recommend next steps**: the code location or config to check, a fix, an alert for the
   new failure mode (LogQL in [references/log-sources.md](references/log-sources.md)), or
   log changes (missing request ids, errors logged at info level, secrets in logs).
6. **If secrets appear in logs** (the script redacts common patterns in its output, not in
   the source files), tell the user which cluster shows them and that the credential should
   be rotated and the logging fixed. Never repeat the value.

## Output

```
Log clusters: 12,408 lines, 1,932 errors, 7 clusters (2 NEW since baseline)

1. NEW  ERROR x1,204 (62%) 14:03-14:31  upstream <ip> timed out after <num>
        -> payments-gateway calls time out; starts with the 14:03 deploy; check the new 30s client timeout
2. NEW  ERROR x611 (32%)  14:04-14:31   payment failed for order <num>: card declined
        -> consequence of 1 (retries mark cards declined); same root cause
3.      ERROR x97 (5%)    all day       ValueError: missing field "<str>"  (worker.py:77)
        -> known background noise; bad input from the import job
Next: roll back or fix the timeout; add a LogQL alert for cluster 1.
```
