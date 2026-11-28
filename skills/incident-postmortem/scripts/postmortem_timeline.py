#!/usr/bin/env python3
"""Build an incident timeline and response metrics (TTD, TTA, TTM, TTR) from raw notes, then a postmortem draft.

Input: text lines ("2026-11-20 14:03 [detected] HighErrorRate fired"), CSV (time,event[,tag]) or
JSON (list of {time, event, tag}, or {"incident": {...}, "events": [...]}). Tags mark milestones:
start, detected, acknowledged, mitigated, resolved (aliases such as impact, alert, ack, fixed are
accepted). Prints a Markdown timeline + metrics, a full postmortem draft (--template) or JSON.
Offline; nothing is posted anywhere.

Exit codes: 0 = ok, 1 = timeline problems (missing or out-of-order milestones), 2 = unreadable input.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

MILESTONES = ["start", "detected", "acknowledged", "mitigated", "resolved"]
ALIASES = {
    "start": "start",
    "impact": "start",
    "impact-start": "start",
    "began": "start",
    "begin": "start",
    "detected": "detected",
    "detect": "detected",
    "detection": "detected",
    "alert": "detected",
    "alerted": "detected",
    "reported": "detected",
    "acknowledged": "acknowledged",
    "ack": "acknowledged",
    "acked": "acknowledged",
    "engaged": "acknowledged",
    "mitigated": "mitigated",
    "mitigate": "mitigated",
    "mitigation": "mitigated",
    "workaround": "mitigated",
    "resolved": "resolved",
    "resolve": "resolved",
    "fixed": "resolved",
    "recovered": "resolved",
    "end": "resolved",
}
TIME_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(?P<ts>(?:\d{4}-\d{2}-\d{2}[T ])?\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?)"
    r"\s*(?P<tz>Z|UTC|GMT|[+-]\d{2}:?\d{2})?\s*(?:[-|:]\s*)?(?P<rest>.*)$"
)
TAG_RE = re.compile(r"^\[([A-Za-z-]+)\]\s*|\s*\[([A-Za-z-]+)\]\s*$")


def parse_tz(text: str | None, default: timezone) -> timezone:
    if not text or text in ("Z", "UTC", "GMT"):
        return timezone.utc if text else default
    m = re.match(r"([+-])(\d{2}):?(\d{2})", text)
    sign = 1 if m.group(1) == "+" else -1
    return timezone(sign * timedelta(hours=int(m.group(2)), minutes=int(m.group(3))))


def parse_ts(text: str, tz_text: str | None, default_tz: timezone, date: str | None) -> tuple[datetime, bool]:
    """Return (aware datetime, had_explicit_tz)."""
    text = text.strip().replace(" ", "T")
    m = re.match(r"^(.*?)(Z|[+-]\d{2}:?\d{2})$", text)
    if m and ":" in m.group(1):
        text, tz_text = m.group(1), tz_text or m.group(2)
    if "T" not in text:
        if not date:
            raise ValueError(f"time '{text}' has no date; pass --date YYYY-MM-DD")
        text = f"{date}T{text}"
    if text.count(":") == 1:
        text += ":00"
    dt = datetime.fromisoformat(text.split(".")[0])
    tz = parse_tz(tz_text, default_tz)
    return dt.replace(tzinfo=tz), tz_text is not None


def tag_of(raw: str | None) -> str | None:
    if not raw:
        return None
    return ALIASES.get(raw.strip().lower(), raw.strip().lower())


def parse_events(text: str, default_tz: timezone, date: str | None):
    """Return (incident meta, events, problems)."""
    problems = []
    meta = {}
    rows = []
    stripped = text.strip()
    if stripped.startswith(("{", "[")):
        data = json.loads(stripped)
        if isinstance(data, dict):
            meta = data.get("incident") or {}
            data = data.get("events") or []
        for item in data:
            rows.append((str(item.get("time", "")), str(item.get("event") or item.get("text") or ""), item.get("tag")))
    elif re.match(r"^\s*time\s*,", stripped, re.I):
        for row in csv.DictReader(io.StringIO(stripped)):
            low = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            rows.append((low.get("time", ""), low.get("event", ""), low.get("tag") or None))
    else:
        for n, line in enumerate(text.splitlines(), 1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            m = TIME_RE.match(line)
            if not m:
                problems.append(
                    {
                        "severity": "low",
                        "check": "line.no_time",
                        "message": f"line {n} has no time: {line.strip()[:80]}",
                    }
                )
                continue
            rest = m.group("rest").strip()
            tag = None
            t = TAG_RE.search(rest)
            if t:
                tag = t.group(1) or t.group(2)
                rest = (rest[: t.start()] + " " + rest[t.end() :]).strip()
            ts = m.group("ts") + (m.group("tz") if m.group("tz") and m.group("tz")[0] in "+-" else "")
            tz = m.group("tz") if m.group("tz") and m.group("tz")[0] not in "+-" else None
            rows.append((ts, rest, tag, tz))
    events = []
    no_tz = 0
    for row in rows:
        ts_text, desc, tag = row[0], row[1], row[2]
        tz_text = row[3] if len(row) > 3 else None
        try:
            when, explicit = parse_ts(ts_text, tz_text, default_tz, date)
        except ValueError as exc:
            problems.append({"severity": "high", "check": "time.invalid", "message": str(exc)})
            continue
        no_tz += 0 if explicit else 1
        events.append({"time": when, "event": desc, "tag": tag_of(tag)})
    if no_tz:
        problems.append(
            {
                "severity": "info",
                "check": "time.no_timezone",
                "message": f"{no_tz} time(s) without a timezone; assumed {default_tz.tzname(None)}",
            }
        )
    return meta, events, problems


def analyse(events):
    problems = []
    original = [e["time"] for e in events]
    events = sorted(events, key=lambda e: e["time"])
    if original != [e["time"] for e in events]:
        problems.append(
            {"severity": "info", "check": "events.unsorted", "message": "events were not in time order; sorted"}
        )
    marks = {}
    for e in events:
        if e["tag"] in MILESTONES:
            if e["tag"] in marks:
                problems.append(
                    {
                        "severity": "low",
                        "check": "milestone.duplicate",
                        "message": f"more than one [{e['tag']}]; using the first",
                    }
                )
                continue
            marks[e["tag"]] = e["time"]
    for name, sev in (
        ("start", "medium"),
        ("detected", "medium"),
        ("resolved", "medium"),
        ("mitigated", "low"),
        ("acknowledged", "low"),
    ):
        if name not in marks:
            problems.append({"severity": sev, "check": f"milestone.missing_{name}", "message": f"no [{name}] event"})
    present = [m for m in MILESTONES if m in marks]
    for a, b in zip(present, present[1:]):
        if marks[b] < marks[a]:
            problems.append(
                {
                    "severity": "high",
                    "check": "milestone.order",
                    "message": f"[{b}] at {marks[b]:%H:%M} is before [{a}] at {marks[a]:%H:%M}",
                }
            )
    metrics = {}

    def span(key, a, b):
        if a in marks and b in marks:
            metrics[key] = int((marks[b] - marks[a]).total_seconds())

    span("time_to_detect", "start", "detected")
    span("time_to_acknowledge", "detected", "acknowledged")
    span("time_to_mitigate", "start", "mitigated")
    span("time_to_resolve", "start", "resolved")
    end = marks.get("mitigated") or marks.get("resolved")
    if "start" in marks and end:
        metrics["customer_impact"] = int((end - marks["start"]).total_seconds())
    if "start" in marks and end:
        inside = [e["time"] for e in events if marks["start"] <= e["time"] <= end]
        gaps = [(b - a).total_seconds() for a, b in zip(inside, inside[1:])]
        if gaps and max(gaps) > 3600:
            problems.append(
                {
                    "severity": "info",
                    "check": "timeline.gap",
                    "message": f"{int(max(gaps) // 60)} min without any event during the impact; add what happened",
                }
            )
    return events, marks, metrics, problems


def fmt_span(seconds: int | None) -> str:
    if seconds is None:
        return "unknown"
    sign = "-" if seconds < 0 else ""
    seconds = abs(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return sign + (f"{h}h {m:02d}m" if h else f"{m}m {s:02d}s" if s else f"{m}m")


def markdown_timeline(events, metrics, tz_label: str) -> str:
    lines = [f"| Time ({tz_label}) | Event |", "| --- | --- |"]
    for e in events:
        tag = f"**{e['tag'].upper()}** " if e["tag"] in MILESTONES else (f"[{e['tag']}] " if e["tag"] else "")
        desc = e["event"].replace("|", "\\|")
        lines.append(f"| {e['time']:%Y-%m-%d %H:%M} | {tag}{desc} |")
    lines += ["", "| Metric | Value |", "| --- | --- |"]
    labels = [
        ("time_to_detect", "Time to detect (start -> detected)"),
        ("time_to_acknowledge", "Time to acknowledge (detected -> ack)"),
        ("time_to_mitigate", "Time to mitigate (start -> mitigated)"),
        ("time_to_resolve", "Time to resolve (start -> resolved)"),
        ("customer_impact", "Customer impact duration"),
    ]
    for key, label in labels:
        lines.append(f"| {label} | {fmt_span(metrics.get(key))} |")
    return "\n".join(lines)


def postmortem(meta, events, marks, metrics, tz_label) -> str:
    title = meta.get("title") or "TITLE: what users experienced, e.g. 'Checkout errors for 42 minutes'"
    sev = meta.get("severity") or "SEV?"
    start = f"{marks['start']:%Y-%m-%d %H:%M} {tz_label}" if "start" in marks else "unknown"
    return f"""# Postmortem: {title}

| | |
| --- | --- |
| Severity | {sev} |
| Status | Draft |
| Impact start | {start} |
| Customer impact | {fmt_span(metrics.get("customer_impact"))} |
| Time to detect | {fmt_span(metrics.get("time_to_detect"))} |
| Owner | {meta.get("owner") or "NAME"} |

This is a blameless postmortem: it describes systems and decisions, not people's mistakes.

## Summary

TODO: 2-4 sentences. What broke, who was affected, how long, how it was fixed.

## Impact

TODO: users/requests affected (numbers), revenue or SLO error budget consumed, data loss (yes/no).

## Timeline

{markdown_timeline(events, metrics, tz_label)}

## Root cause and contributing factors

TODO: the technical cause, then the conditions that let it happen (missing test, alert, review, limit).
Ask "why" until you reach something the team can change.

## Detection

TODO: how we found out (alert, customer, engineer). Would an alert have caught it sooner? Which one?

## Response and recovery

TODO: what worked, what slowed us down (access, runbooks, tooling, unclear ownership).

## What went well

- TODO

## Where we got lucky

- TODO

## Action items

| Action | Type | Owner | Due | Ticket |
| --- | --- | --- | --- | --- |
| TODO | prevent / detect / mitigate / process | NAME | YYYY-MM-DD | LINK |
"""


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("path", help="timeline file (.txt/.md, .csv, .json) or - for stdin")
    p.add_argument("--tz", default="+00:00", help="timezone for times without one, e.g. +06:00 (default UTC)")
    p.add_argument("--date", help="date for lines that only have HH:MM (YYYY-MM-DD)")
    p.add_argument("--template", action="store_true", help="print a full postmortem draft")
    p.add_argument("--title", help="incident title for --template")
    p.add_argument("--severity", help="incident severity for --template, e.g. SEV2")
    p.add_argument("--json", action="store_true", help="print JSON")
    args = p.parse_args(argv)
    try:
        default_tz = parse_tz(args.tz if args.tz not in ("UTC", "Z") else None, timezone.utc)
        text = sys.stdin.read() if args.path == "-" else Path(args.path).read_text(encoding="utf-8")
        meta, events, problems = parse_events(text, default_tz, args.date)
    except (OSError, ValueError, AttributeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not events:
        print("error: no events with a time found", file=sys.stderr)
        return 2
    events, marks, metrics, more = analyse(events)
    problems += more
    if args.title:
        meta["title"] = args.title
    if args.severity:
        meta["severity"] = args.severity
    tz_label = events[0]["time"].strftime("%z") or "UTC"
    tz_label = "UTC" if tz_label == "+0000" else tz_label
    if args.json:
        print(
            json.dumps(
                {
                    "incident": meta,
                    "events": [{**e, "time": e["time"].isoformat()} for e in events],
                    "milestones": {k: v.isoformat() for k, v in marks.items()},
                    "metrics_seconds": metrics,
                    "problems": problems,
                },
                indent=2,
            )
        )
    elif args.template:
        print(postmortem(meta, events, marks, metrics, tz_label))
    else:
        print(markdown_timeline(events, metrics, tz_label))
    if problems and not args.json:
        print("", file=sys.stderr)
        for prob in problems:
            print(f"{prob['severity'].upper():6} {prob['check']}: {prob['message']}", file=sys.stderr)
    return 1 if any(pr["severity"] in ("medium", "high") for pr in problems) else 0


if __name__ == "__main__":
    sys.exit(main())
