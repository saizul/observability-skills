#!/usr/bin/env python3
"""Parse log files (JSON lines, logfmt or plain text) and cluster errors into message templates.

Numbers, UUIDs, IPs, hex ids, timestamps, emails, URLs' query strings and quoted values are
masked, so "user 42 not found" and "user 97 not found" become one cluster. Multi-line stack
traces are kept with their first line. Samples are redacted (tokens, passwords, emails). With
--baseline (a previous --json report), clusters that did not exist before are marked new.
Reads files, directories, .gz files or stdin; never sends anything anywhere.

Exit codes: 0 = ok, 1 = new clusters vs --baseline, or more matching events than --max-events,
2 = unreadable input.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

LEVELS = ["trace", "debug", "info", "warn", "error", "fatal"]
LEVEL_ALIASES = {
    "trace": "trace",
    "debug": "debug",
    "dbg": "debug",
    "info": "info",
    "information": "info",
    "notice": "info",
    "inf": "info",
    "warn": "warn",
    "warning": "warn",
    "wrn": "warn",
    "error": "error",
    "err": "error",
    "eror": "error",
    "severe": "error",
    "fatal": "fatal",
    "critical": "fatal",
    "crit": "fatal",
    "panic": "fatal",
    "alert": "fatal",
    "emerg": "fatal",
}
PINO_LEVELS = {10: "trace", 20: "debug", 30: "info", 40: "warn", 50: "error", 60: "fatal"}
LEVEL_KEYS = ("level", "lvl", "severity", "loglevel", "log.level", "levelname", "severity_text", "SeverityText")
MSG_KEYS = ("msg", "message", "error.message", "error", "err", "event", "body", "Body", "log")
TIME_KEYS = ("time", "timestamp", "ts", "@timestamp", "datetime", "date", "Timestamp")
PLAIN_LEVEL_RE = re.compile(
    r"\b(TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|ERR|SEVERE|FATAL|CRITICAL|CRIT|PANIC)\b|\[(\w+)\]", re.I
)
TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?")
CONTINUATION_RE = re.compile(
    r"^(\s+\S|Traceback \(most recent call last\)|Caused by:|\tat |\s*at [\w.$<>]+\(|\s*\.\.\. \d+ more)"
)
EXC_LINE_RE = re.compile(r"^[A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Fault)\b(?::|$)")
SECRET_KV_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|auth|authorization|session|cookie)"
    r"(\"?\s*[:=]\s*\"?)(?!(?:bearer|basic)\s)([^\s\"&,;]+)"
)
BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
MASKS = [
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"), "<uuid>"),
    (TS_RE, "<ts>"),
    (EMAIL_RE, "<email>"),
    (re.compile(r"(https?://[^\s?\"']+)\?[^\s\"']*"), r"\1?<query>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"), "<ip>"),
    (re.compile(r"\b(?:[0-9a-fA-F]{1,4}:){4,7}[0-9a-fA-F]{1,4}\b"), "<ip>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<hex>"),
    (re.compile(r"\b(?=[0-9a-fA-F]*\d)(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{8,}\b"), "<hex>"),
    (re.compile(r"\"[^\"]{1,200}\"|'[^']{1,200}'"), '"<str>"'),
    (re.compile(r"(?<![\w<])[-+]?\d+(?:\.\d+)?(?:ms|s|m|h|kb|mb|gb|b|%)?\b", re.I), "<num>"),
]


def normalize_level(value) -> str | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return PINO_LEVELS.get(value)
    if value is None:
        return None
    return LEVEL_ALIASES.get(str(value).strip().lower())


def redact(text: str) -> str:
    text = BEARER_RE.sub(lambda m: m.group(1) + " <redacted>", text)
    text = SECRET_KV_RE.sub(lambda m: m.group(1) + m.group(2) + "<redacted>", text)
    return EMAIL_RE.sub("<email>", text)


def template(message: str) -> str:
    first = message.strip().splitlines()[0] if message.strip() else ""
    first = redact(first)
    for pattern, repl in MASKS:
        first = pattern.sub(repl, first)
    first = re.sub(r"(<num>[\s,]*){3,}", "<num>... ", first)
    return re.sub(r"\s+", " ", first).strip()[:300]


def exception_type(message: str) -> str | None:
    lines = [ln.strip() for ln in message.splitlines() if ln.strip()]
    for ln in reversed(lines):
        m = re.match(r"^([A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Fault|Panic))\b:?", ln)
        if m:
            return m.group(1)
    return None


def get_key(obj: dict, keys):
    for k in keys:
        if k in obj and obj[k] not in (None, ""):
            return obj[k]
        if "." in k:
            cur = obj
            for part in k.split("."):
                cur = cur.get(part) if isinstance(cur, dict) else None
            if cur not in (None, ""):
                return cur
    return None


def parse_logfmt(line: str) -> dict | None:
    pairs = re.findall(r'([\w.@-]+)=("(?:[^"\\]|\\.)*"|\S*)', line)
    if len(pairs) < 2:
        return None
    return {k: v[1:-1].replace('\\"', '"') if v.startswith('"') else v for k, v in pairs}


def parse_line(line: str) -> dict:
    """Return dict with level, message, time (any may be None)."""
    stripped = line.strip()
    if stripped.startswith("{"):
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            obj = None
        if isinstance(obj, dict):
            msg = get_key(obj, MSG_KEYS)
            if isinstance(msg, (dict, list)):
                msg = json.dumps(msg)
            stack = get_key(obj, ("stack", "stacktrace", "stack_trace", "exc_info", "error.stack", "exception"))
            message = str(msg if msg is not None else stripped)
            if isinstance(stack, str) and stack.strip():
                message += "\n" + stack
            return {
                "level": normalize_level(get_key(obj, LEVEL_KEYS)),
                "message": message,
                "time": get_key(obj, TIME_KEYS),
            }
    if "=" in stripped:
        kv = parse_logfmt(stripped)
        if kv and (get_key(kv, LEVEL_KEYS) or get_key(kv, MSG_KEYS)):
            return {
                "level": normalize_level(get_key(kv, LEVEL_KEYS)),
                "message": str(get_key(kv, MSG_KEYS) or stripped),
                "time": get_key(kv, TIME_KEYS),
            }
    level = None
    for m in PLAIN_LEVEL_RE.finditer(stripped[:120]):
        level = normalize_level(m.group(1) or m.group(2))
        if level:
            break
    ts = TS_RE.search(stripped[:60])
    message = stripped
    # Drop the prefix up to and including the level word, so templates start at the message.
    m = PLAIN_LEVEL_RE.search(stripped[:120])
    if level and m and re.fullmatch(r"[\d\s:.,TZ+/|()\[\]-]*(?:\[?[\w.-]+\]?\s*)?", stripped[: m.start()]):
        message = stripped[m.end() :].lstrip(" :-]|") or stripped
    elif ts:
        message = stripped[ts.end() :].strip() or stripped
    return {"level": level, "message": message, "time": ts.group(0) if ts else None}


def parse_time(value):
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        v = float(value)
        if v > 1e14:
            v /= 1e6
        elif v > 1e11:
            v /= 1e3
        try:
            return datetime.fromtimestamp(v, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).replace(",", ".")
    m = TS_RE.search(text)
    return m.group(0).replace(" ", "T") if m else None


def read_events(lines, source: str):
    """Yield events, joining continuation lines (stack traces) onto the previous event."""
    current = None
    for raw in lines:
        line = raw.rstrip("\n")
        if not line.strip():
            continue
        joins = CONTINUATION_RE.match(line) or (
            "Traceback" in (current or {}).get("message", "") and EXC_LINE_RE.match(line)
        )
        if current is not None and joins and not line.lstrip().startswith("{"):
            current["message"] += "\n" + line.strip()
            if current["level"] is None and line.startswith("Traceback"):
                current["level"] = "error"
            continue
        if current is not None:
            yield current
        ev = parse_line(line)
        ev["source"] = source
        current = ev
    if current is not None:
        yield current


def open_lines(path: Path):
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, encoding="utf-8", errors="replace")


def cluster(events, min_level: str, include_unleveled: bool):
    rank = LEVELS.index(min_level)
    clusters = {}
    matched = 0
    total = 0
    for ev in events:
        total += 1
        level = ev["level"]
        if level is None:
            if not (include_unleveled or exception_type(ev["message"])):
                continue
            level = "error" if exception_type(ev["message"]) else "unknown"
        elif LEVELS.index(level) < rank:
            continue
        matched += 1
        tpl = template(ev["message"])
        exc = exception_type(ev["message"])
        key = hashlib.sha1(f"{level}|{exc or ''}|{tpl}".encode()).hexdigest()[:12]
        c = clusters.get(key)
        ts = parse_time(ev.get("time"))
        if c is None:
            sample = redact(ev["message"])
            sample_lines = sample.splitlines()
            c = clusters[key] = {
                "id": key,
                "level": level,
                "template": tpl,
                "exception": exc,
                "count": 0,
                "first_seen": ts,
                "last_seen": ts,
                "sample": "\n".join(sample_lines[:8]) + ("\n..." if len(sample_lines) > 8 else ""),
                "sources": [],
            }
        c["count"] += 1
        if ts:
            c["first_seen"] = min(filter(None, [c["first_seen"], ts]))
            c["last_seen"] = max(filter(None, [c["last_seen"], ts]))
        if ev["source"] not in c["sources"]:
            c["sources"].append(ev["source"])
    ordered = sorted(clusters.values(), key=lambda c: (-c["count"], c["template"]))
    for c in ordered:
        c["percent"] = round(100 * c["count"] / matched, 1) if matched else 0.0
    return ordered, matched, total


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("paths", nargs="+", help="log files, directories (*.log, *.jsonl, *.gz, *.txt) or - for stdin")
    p.add_argument("--level", default="error", choices=LEVELS, help="minimum level to cluster (default error)")
    p.add_argument("--include-unleveled", action="store_true", help="also cluster lines without a level")
    p.add_argument("--top", type=int, default=20, help="clusters to show (default 20; JSON has all)")
    p.add_argument("--baseline", help="previous --json report; mark clusters that are new")
    p.add_argument("--max-events", type=int, help="exit 1 when more matching events than this")
    p.add_argument("--json", action="store_true", help="print JSON")
    args = p.parse_args(argv)

    def all_events():
        for item in args.paths:
            if item == "-":
                yield from read_events(sys.stdin, "stdin")
                continue
            path = Path(item)
            files = (
                sorted(
                    f for f in path.rglob("*") if f.is_file() and f.suffix in (".log", ".jsonl", ".json", ".gz", ".txt")
                )
                if path.is_dir()
                else [path]
            )
            for f in files:
                with open_lines(f) as fh:
                    yield from read_events(fh, str(f))

    try:
        clusters, matched, total = cluster(all_events(), args.level, args.include_unleveled)
        baseline_ids = None
        if args.baseline:
            data = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
            baseline_ids = {c["id"] for c in data.get("clusters", [])}
    except (OSError, json.JSONDecodeError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    new = []
    if baseline_ids is not None:
        for c in clusters:
            c["new"] = c["id"] not in baseline_ids
            if c["new"]:
                new.append(c)
    report = {
        "lines_parsed": total,
        "matching_events": matched,
        "min_level": args.level,
        "cluster_count": len(clusters),
        "new_cluster_count": len(new) if baseline_ids is not None else None,
        "clusters": clusters,
    }
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{matched} event(s) at level >= {args.level} out of {total}, {len(clusters)} cluster(s)")
        if baseline_ids is not None:
            print(f"{len(new)} new cluster(s) since the baseline")
        for c in clusters[: args.top]:
            flag = " NEW" if c.get("new") else ""
            when = f" {c['first_seen']} .. {c['last_seen']}" if c["first_seen"] else ""
            print(f"\n[{c['id']}]{flag} {c['level'].upper()} x{c['count']} ({c['percent']}%){when}")
            print(f"  template: {c['template']}")
            if c["exception"]:
                print(f"  exception: {c['exception']}")
            print("  sample:   " + c["sample"].replace("\n", "\n            "))
            if len(c["sources"]) > 1:
                print(f"  sources:  {', '.join(c['sources'][:5])}")
        if len(clusters) > args.top:
            print(f"\n... {len(clusters) - args.top} more (use --top or --json)")
    if new:
        return 1
    if args.max_events is not None and matched > args.max_events:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
