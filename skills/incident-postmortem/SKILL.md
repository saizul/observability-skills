---
name: incident-postmortem
description: Write blameless incident postmortems (post-incident reviews) from raw notes - a script turns timestamped notes, chat exports, CSV or JSON into a clean timeline with start/detected/acknowledged/mitigated/resolved milestones, computes time to detect, acknowledge, mitigate and resolve and the customer impact duration, flags missing or out-of-order milestones and unexplained gaps, and prints a full postmortem draft (summary, impact, timeline, root cause and contributing factors, detection, response, what went well, action items table). Use when the user asks to write a postmortem, incident report, RCA or post-incident review, turn incident notes or a Slack channel into a timeline, compute MTTD/MTTR for an incident, or review a draft postmortem for blame and weak action items.
license: MIT
compatibility: Python 3.8+ standard library only. Offline; never posts to Slack, status pages or ticket systems.
metadata:
  author: Saizul Amin
  version: "0.1.0"
---

# Incident postmortem

A postmortem exists to change the system, not to find who to blame. Get the timeline
exactly right with the script, then spend the effort on contributing factors and on action
items that would have prevented or shortened the incident.

Paths below are relative to this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`).

## When to use

- "Write the postmortem for yesterday's outage", "turn these notes into an incident report"
- "What was our time to detect / resolve?", "review this postmortem draft"
- After an SLO violation found with `slo-error-budget`

## When not to use

- The incident is still ongoing: help mitigate first (logs: `log-error-clustering`,
  metrics: `promql-helper`); write the postmortem after
- Security incidents with legal or disclosure implications: draft only the technical
  timeline and tell the user to involve their security/legal owners

## Workflow

1. **Collect sources.** Alert notifications, the incident channel export, deploy history,
   on-call tool timeline, status page updates, the user's own notes. Ask for the timezone.
   Remove customer personal data before working with the text.
2. **Write a raw timeline file**, one event per line, with milestone tags:
   ```text
   2026-11-20 14:03 UTC [start] Deploy v2.31 reaches 100% of pods
   2026-11-20 14:09 UTC [detected] CheckoutErrorBudgetBurn fires
   2026-11-20 14:12 UTC [ack] On-call acknowledges
   2026-11-20 14:31 UTC [mitigated] Rolled back to v2.30
   2026-11-20 15:10 UTC [resolved] Error rate normal for 30 minutes
   ```
   `[start]` is when users were first affected (often before anyone noticed: check metrics),
   not when the alert fired. CSV (`time,event,tag`) and JSON are accepted too.
3. **Build and check the timeline.**
   ```bash
   python3 scripts/postmortem_timeline.py timeline.txt                  # Markdown timeline + metrics
   python3 scripts/postmortem_timeline.py notes.txt --date 2026-11-20 --tz +06:00
   python3 scripts/postmortem_timeline.py timeline.txt --template --title "Checkout errors for 28 minutes" --severity SEV2 > postmortem.md
   python3 scripts/postmortem_timeline.py timeline.json --json
   ```
   Exit 1 = missing start/detected/resolved or milestones out of order: fix the timeline
   (ask the user, do not invent times). Problems are printed to stderr.
4. **Fill the draft** with [references/writing-guide.md](references/writing-guide.md):
   - Summary and impact in numbers (requests failed, users, revenue, error budget used).
   - Root cause plus contributing factors (why did it ship, why was detection slow, why
     was mitigation slow). Use "how did the system allow this", never "who did this".
   - Detection: compare time to detect with the alerts that existed. Would an SLO burn-rate
     alert have fired earlier?
   - What went well and where we got lucky.
5. **Action items.** Each one specific, owned, dated and tracked; tagged prevent / detect /
   mitigate / process. Reject "be more careful" and "improve monitoring" style items and
   rewrite them (examples in the guide). Prefer few high-value items.
6. **Review for blame.** Scan for names attached to mistakes, "should have", "failed to",
   "human error". Rewrite as system conditions. Leave decisions about publishing,
   distribution and customer communication to the user.

## Output

```
Timeline: 6 events, 0 problems
| Metric | Value |  TTD 6m, TTA 3m, TTM 28m, TTR 1h 07m, impact 28m

postmortem.md drafted: summary, impact, timeline, root cause (bad connection pool
default in v2.31), 3 contributing factors, 5 action items (2 prevent, 2 detect, 1 process).
Open questions for you: exact number of failed payments; who owns action item 4?
```
