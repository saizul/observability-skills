#!/usr/bin/env python3
"""Lint Prometheus alerting and recording rules (rule files, PrometheusRule CRDs, /api/v1/rules JSON).

Reports missing `for`, missing severity/summary/runbook, `$value` in labels, high-cardinality
grouping, expressions without a threshold, short rate windows, invalid durations and names,
duplicate groups and alerts. Read-only and offline. PyYAML is used when installed; otherwise a
built-in YAML subset parser reads ordinary rule files (or pass JSON).

Exit codes: 0 = no findings at or above --fail-on, 1 = findings, 2 = unreadable input.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

SEVERITIES = ["info", "low", "medium", "high"]
KNOWN_SEVERITY_LABELS = {"critical", "warning", "info", "page", "ticket", "error", "none", "high", "medium", "low"}
HIGH_CARDINALITY = {
    "user",
    "user_id",
    "userid",
    "uid",
    "customer_id",
    "account_id",
    "tenant_id",
    "session",
    "session_id",
    "request_id",
    "trace_id",
    "span_id",
    "correlation_id",
    "email",
    "url",
    "uri",
    "path",
    "query",
    "client_ip",
    "remote_addr",
    "ip",
    "order_id",
}
NAME_RE = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
DURATION_RE = re.compile(r"^(?:(\d+)y)?(?:(\d+)w)?(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?(?:(\d+)ms)?$")
DURATION_UNITS = [365 * 86400, 7 * 86400, 86400, 3600, 60, 1, 0.001]
COUNTER_SUFFIXES = ("_total", "_count", "_sum", "_bucket", "_created")


# --- BEGIN mini-yaml (identical in every script; tests/test_mini_yaml.py checks the copies) ---
class YamlError(ValueError):
    """Raised when text is outside the YAML subset this parser understands."""


def _yaml_starts(text, chars):
    return bool(text) and text[0] in chars


_YAML_SCALARS = {"null": None, "~": None, "": None, "true": True, "false": False}


def _yaml_scalar(text, lineno):
    text = text.strip()
    if not text:
        return None
    if text[0] in "&*!":
        raise YamlError(f"line {lineno}: anchors, aliases and tags need PyYAML (pip install pyyaml) or JSON input")
    if text[0] in "'\"":
        value, rest = _yaml_quoted(text, lineno)
        if rest.strip():
            raise YamlError(f"line {lineno}: unexpected text after quoted string")
        return value
    if text[0] in "[{":
        value, rest = _yaml_flow(text, 0, lineno)
        if text[rest:].strip():
            raise YamlError(f"line {lineno}: unexpected text after flow collection")
        return value
    low = text.lower()
    if low in _YAML_SCALARS:
        return _YAML_SCALARS[low]
    try:
        if re.fullmatch(r"[-+]?\d+", text):
            return int(text)
        if re.fullmatch(r"[-+]?(\d+\.\d*|\.\d+|\d+)([eE][-+]?\d+)?", text):
            return float(text)
    except ValueError:
        pass
    return text


def _yaml_quoted(text, lineno):
    quote = text[0]
    out = []
    i = 1
    while i < len(text):
        ch = text[i]
        if quote == "'" and ch == "'":
            if text[i + 1 : i + 2] == "'":
                out.append("'")
                i += 2
                continue
            return "".join(out), text[i + 1 :]
        if quote == '"' and ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/"}.get(nxt, "\\" + nxt))
            i += 2
            continue
        if quote == '"' and ch == '"':
            return "".join(out), text[i + 1 :]
        out.append(ch)
        i += 1
    raise YamlError(f"line {lineno}: unterminated quoted string")


def _yaml_flow(text, i, lineno):
    """Parse a flow collection starting at text[i]; return (value, index after it)."""
    opener = text[i]
    closer = "]" if opener == "[" else "}"
    result = [] if opener == "[" else {}
    i += 1
    while True:
        while i < len(text) and text[i] in " \t\n,":
            i += 1
        if i >= len(text):
            raise YamlError(f"line {lineno}: unterminated flow collection")
        if text[i] == closer:
            return result, i + 1
        item, i = _yaml_flow_item(text, i, lineno, closer)
        if opener == "[":
            result.append(item)
            continue
        while i < len(text) and text[i] in " \t\n":
            i += 1
        if i >= len(text) or text[i] != ":":
            raise YamlError(f"line {lineno}: expected ':' in flow mapping")
        i += 1
        while i < len(text) and text[i] in " \t\n":
            i += 1
        value, i = _yaml_flow_item(text, i, lineno, closer)
        result[str(item)] = value


def _yaml_flow_item(text, i, lineno, closer):
    if text[i] in "[{":
        return _yaml_flow(text, i, lineno)
    if text[i] in "'\"":
        value, rest = _yaml_quoted(text[i:], lineno)
        return value, len(text) - len(rest)
    j = i
    while j < len(text) and text[j] not in ",\n" + closer:
        if text[j] == ":" and (j + 1 >= len(text) or text[j + 1] in " \t\n"):
            break
        j += 1
    return _yaml_scalar(text[i:j], lineno), j


def _yaml_strip_comment(text):
    if _yaml_starts(text, "'\""):
        try:
            _, rest = _yaml_quoted(text, 0)
        except YamlError:
            return text.rstrip()
        cut = rest.find("#")
        return text[: len(text) - len(rest)] + (rest[:cut] if cut >= 0 else rest).rstrip()
    m = re.search(r"(^|\s)#", text)
    return (text[: m.start()] if m else text).rstrip()


def _yaml_split_key(text, lineno):
    """Return (key, rest) when text is 'key: value', else None."""
    if _yaml_starts(text, "'\""):
        key, rest = _yaml_quoted(text, lineno)
        rest = rest.lstrip()
        if rest.startswith(":") and (len(rest) == 1 or rest[1] in " \t"):
            return key, rest[1:]
        return None
    if _yaml_starts(text, "[{#") or _yaml_is_seq(text):
        return None
    m = re.match(r"^([^:]+?)\s*:(\s|$)", text)
    if not m:
        return None
    return m.group(1), text[m.end() :]


class _YamlLines:
    def __init__(self, text):
        self.raw = text.replace("\t", "    ").splitlines()
        self.items = []  # [indent, content, lineno]
        for n, line in enumerate(self.raw, 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped in ("---", "...") or stripped.startswith("--- "):
                if self.items:
                    break
                continue
            if stripped.startswith("%"):
                continue
            self.items.append([len(line) - len(line.lstrip(" ")), line.strip(), n])
        self.pos = 0

    def peek(self):
        return self.items[self.pos] if self.pos < len(self.items) else None


def _yaml_is_seq(content):
    return content == "-" or content.startswith("- ")


def _yaml_block(lines, indent):
    head = lines.peek()
    if head is None:
        return None
    if _yaml_is_seq(head[1]):
        return _yaml_seq(lines, head[0])
    if _yaml_split_key(head[1], head[2]) is not None:
        return _yaml_map(lines, head[0])
    lines.pos += 1
    text = head[1]
    # multi-line plain or quoted scalar
    while lines.peek() is not None and lines.peek()[0] > indent and not text.startswith(("'", '"', "[", "{")):
        text += " " + lines.peek()[1]
        lines.pos += 1
    return _yaml_scalar(_yaml_strip_comment(text), head[2])


def _yaml_value(lines, indent, rest, lineno):
    rest = _yaml_strip_comment(rest.strip())
    if rest in ("|", ">", "|-", ">-", "|+", ">+"):
        return _yaml_block_scalar(lines, indent, rest, lineno)
    if _yaml_starts(rest, "[{"):
        depth_text = rest
        while True:
            try:
                value, _ = _yaml_flow(depth_text, 0, lineno)
                return value
            except YamlError:
                nxt = lines.peek()
                if nxt is None or nxt[0] <= indent:
                    raise
                depth_text += "\n" + _yaml_strip_comment(nxt[1])
                lines.pos += 1
    if rest:
        if not _yaml_starts(rest, "'\""):
            while lines.peek() is not None and lines.peek()[0] > indent:
                nxt = lines.peek()
                if _yaml_is_seq(nxt[1]) or _yaml_split_key(nxt[1], nxt[2]) is not None:
                    raise YamlError(f"line {nxt[2]}: mapping or sequence under a scalar value")
                rest += " " + _yaml_strip_comment(nxt[1])
                lines.pos += 1
        return _yaml_scalar(rest, lineno)
    nxt = lines.peek()
    if nxt is None:
        return None
    if nxt[0] > indent:
        return _yaml_block(lines, nxt[0])
    if nxt[0] == indent and _yaml_is_seq(nxt[1]):
        return _yaml_seq(lines, indent)
    return None


def _yaml_block_scalar(lines, indent, style, lineno):
    start = lines.items[lines.pos - 1][2]  # raw line number of the key line
    raw = lines.raw
    body = []
    n = start
    block_indent = None
    while n < len(raw):
        line = raw[n]
        if line.strip():
            ind = len(line) - len(line.lstrip(" "))
            if ind <= indent:
                break
            if block_indent is None:
                block_indent = ind
            body.append(line[block_indent:] if ind >= block_indent else line.strip())
        else:
            body.append("")
        n += 1
    while lines.peek() is not None and lines.peek()[2] <= n:
        lines.pos += 1
    while body and body[-1] == "":
        body.pop()
    if style[0] == "|":
        text = "\n".join(body)
    else:
        paras, cur = [], []
        for b in body:
            if b == "":
                paras.append(" ".join(cur))
                cur = []
            else:
                cur.append(b)
        paras.append(" ".join(cur))
        text = "\n".join(paras)
    if not style.endswith("-") and body:
        text += "\n"
    return text


def _yaml_map(lines, indent):
    result = {}
    while True:
        item = lines.peek()
        if item is None or item[0] < indent:
            return result
        if item[0] > indent:
            raise YamlError(f"line {item[2]}: unexpected indentation")
        if _yaml_is_seq(item[1]):
            return result
        split = _yaml_split_key(item[1], item[2])
        if split is None:
            raise YamlError(f"line {item[2]}: expected 'key: value'")
        key, rest = split
        if key in result:
            raise YamlError(f"line {item[2]}: duplicate key '{key}'")
        lines.pos += 1
        result[key] = _yaml_value(lines, indent, rest, item[2])


def _yaml_seq(lines, indent):
    result = []
    while True:
        item = lines.peek()
        if item is None or item[0] != indent or not _yaml_is_seq(item[1]):
            if item is not None and item[0] > indent:
                raise YamlError(f"line {item[2]}: unexpected indentation")
            return result
        rest = item[1][1:].lstrip()
        if not rest:
            lines.pos += 1
            nxt = lines.peek()
            result.append(_yaml_block(lines, nxt[0]) if nxt is not None and nxt[0] > indent else None)
            continue
        # Re-read the text after '- ' as a nested block at its own column.
        offset = len(item[1]) - len(rest)
        lines.items[lines.pos] = [indent + offset, rest, item[2]]
        if _yaml_is_seq(rest) or _yaml_split_key(rest, item[2]) is not None:
            result.append(_yaml_block(lines, indent + offset))
        else:
            lines.pos += 1
            result.append(_yaml_value(lines, indent, rest, item[2]))


def mini_yaml_load(text):
    """Parse the block-style YAML subset used by config files (no anchors or tags)."""
    lines = _YamlLines(text)
    if lines.peek() is None:
        return None
    value = _yaml_block(lines, -1)
    leftover = lines.peek()
    if leftover is not None:
        raise YamlError(f"line {leftover[2]}: could not parse (bad indentation?)")
    return value


def load_yaml_or_json(text):
    """JSON first, then PyYAML if installed (unless OBS_SKILLS_NO_PYYAML is set), then mini_yaml_load."""
    stripped = text.lstrip()
    if _yaml_starts(stripped, "{["):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    if not os.environ.get("OBS_SKILLS_NO_PYYAML"):
        try:
            import yaml
        except ImportError:
            yaml = None
        if yaml is not None:
            try:
                return yaml.safe_load(text)
            except yaml.YAMLError as exc:
                raise YamlError(str(exc)) from exc
    return mini_yaml_load(text)


# --- END mini-yaml ---


def parse_duration(value) -> float | None:
    """Prometheus duration ('1h30m', '5m', '0s') -> seconds; None if invalid."""
    if isinstance(value, (bool, int, float)):
        return None  # YAML numbers are rejected by Prometheus: durations need a unit
    text = str(value).strip()
    m = DURATION_RE.match(text)
    if not text or not m or not any(g is not None for g in m.groups()):
        return None
    return sum(int(g) * u for g, u in zip(m.groups(), DURATION_UNITS) if g is not None)


def strip_strings(expr: str) -> str:
    """Replace string literals with empty strings so operators inside them are ignored."""
    return re.sub(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|`[^`]*`', '""', expr)


def strip_matchers(expr: str) -> str:
    return re.sub(r"\{[^{}]*\}", "", strip_strings(expr))


def balanced(expr: str) -> bool:
    pairs = {")": "(", "]": "[", "}": "{"}
    stack = []
    for ch in strip_strings(expr):
        if ch in "([{":
            stack.append(ch)
        elif ch in pairs:
            if not stack or stack.pop() != pairs[ch]:
                return False
    return not stack


def grouping_labels(expr: str) -> set[str]:
    labels = set()
    for m in re.finditer(r"\b(?:by)\s*\(([^)]*)\)", strip_strings(expr)):
        labels.update(x.strip() for x in m.group(1).split(",") if x.strip())
    return labels


def rate_windows(expr: str) -> list[tuple[str, str, float | None]]:
    """(function, window text, seconds) for rate/irate/increase calls with a literal range."""
    out = []
    for m in re.finditer(r"\b(rate|irate|increase)\s*\(\s*([^\[\]()]*?)\[([0-9a-z]+)\]", strip_strings(expr)):
        out.append((m.group(1), m.group(3), parse_duration(m.group(3))))
    return out


def rated_metrics(expr: str) -> list[str]:
    names = []
    for m in re.finditer(r"\b(?:rate|irate|increase)\s*\(\s*([a-zA-Z_:][a-zA-Z0-9_:]*)", strip_strings(expr)):
        names.append(m.group(1))
    return names


def has_threshold(expr: str) -> bool:
    bare = strip_matchers(expr)
    if re.search(r"(==|!=|>=|<=|>|<)", bare):
        return True
    return bool(re.search(r"\b(absent|absent_over_time|vector)\s*\(", bare)) or bool(
        re.search(r"\b(and|unless)\b", bare)
    )


def finding(severity, check, where, message, fix=""):
    return {"severity": severity, "check": check, "where": where, "message": message, "fix": fix}


def extract_groups(doc):
    """Return (groups, source_kind) for rule files, PrometheusRule CRDs and /api/v1/rules JSON."""
    if isinstance(doc, dict):
        if doc.get("kind") == "PrometheusRule" and isinstance(doc.get("spec"), dict):
            return doc["spec"].get("groups") or [], "crd"
        if isinstance(doc.get("data"), dict) and "groups" in doc["data"]:
            groups = []
            for g in doc["data"]["groups"] or []:
                rules = []
                for r in g.get("rules") or []:
                    rule = {"expr": r.get("query", "")}
                    if r.get("type") == "alerting":
                        rule["alert"] = r.get("name")
                        if r.get("duration"):
                            rule["for"] = f"{int(r['duration'])}s"
                    else:
                        rule["record"] = r.get("name")
                    for key in ("labels", "annotations"):
                        if r.get(key):
                            rule[key] = r[key]
                    rules.append(rule)
                interval = g.get("interval")
                interval = f"{int(interval)}s" if isinstance(interval, (int, float)) else interval
                groups.append({"name": g.get("name"), "interval": interval, "rules": rules})
            return groups, "api"
        if "groups" in doc:
            return doc.get("groups") or [], "file"
    raise ValueError("not a Prometheus rule file: expected 'groups', a PrometheusRule or /api/v1/rules output")


def lint_rule(rule, where, interval, opts) -> list[dict]:
    out = []
    if not isinstance(rule, dict):
        return [finding("high", "rule.invalid", where, "rule is not a mapping")]
    alert, record = rule.get("alert"), rule.get("record")
    expr = rule.get("expr")
    expr = "" if expr is None else str(expr)
    if alert and record:
        out.append(finding("high", "rule.alert_and_record", where, "rule sets both 'alert' and 'record'"))
    if not alert and not record:
        return out + [finding("high", "rule.no_name", where, "rule has neither 'alert' nor 'record'")]
    name = str(alert or record)
    if not NAME_RE.match(name):
        out.append(
            finding(
                "high",
                "rule.invalid_name",
                where,
                f"'{name}' is not a valid name",
                "use letters, digits, '_' (and ':' for recording rules), e.g. HighErrorRate",
            )
        )
    if not expr.strip():
        return out + [finding("high", "expr.missing", where, "rule has no expr")]
    if not balanced(expr):
        out.append(finding("high", "expr.unbalanced", where, "unbalanced (), [] or {} in expr", "fix the brackets"))
    for key in ("labels", "annotations"):
        if key in rule and rule[key] is not None and not isinstance(rule[key], dict):
            out.append(finding("high", f"rule.{key}_not_map", where, f"'{key}' must be a mapping"))
    labels = rule.get("labels") if isinstance(rule.get("labels"), dict) else {}
    annotations = rule.get("annotations") if isinstance(rule.get("annotations"), dict) else {}

    big = sorted(grouping_labels(expr) & HIGH_CARDINALITY)
    if big:
        out.append(
            finding(
                "medium",
                "expr.high_cardinality_by",
                where,
                f"groups by high-cardinality label(s) {', '.join(big)}",
                "aggregate these away (one series or alert per user/request/path does not scale)",
            )
        )
    for fn, window, seconds in rate_windows(expr):
        if seconds is not None and seconds < opts.min_rate_window:
            out.append(
                finding(
                    "medium",
                    "expr.short_rate_window",
                    where,
                    f"{fn}() over [{window}] is shorter than {int(opts.min_rate_window)}s",
                    "use a window of at least 4x the scrape interval (e.g. [2m] or more for 30s scrapes)",
                )
            )
    for metric in rated_metrics(expr):
        if not metric.endswith(COUNTER_SUFFIXES):
            out.append(
                finding(
                    "low",
                    "expr.rate_on_non_counter",
                    where,
                    f"rate()/increase() on '{metric}', which does not look like a counter",
                    "use rate() only on counters (*_total); for gauges use deriv() or delta()",
                )
            )

    if record:
        if "for" in rule or "keep_firing_for" in rule:
            out.append(finding("high", "record.has_for", where, "recording rules cannot have 'for'", "remove it"))
        if annotations:
            out.append(finding("high", "record.has_annotations", where, "recording rules cannot have annotations"))
        if ":" not in str(record):
            out.append(
                finding(
                    "low",
                    "record.naming",
                    where,
                    f"'{record}' does not follow level:metric:operations",
                    "e.g. job:http_requests:rate5m",
                )
            )
        return out

    # Alerting rules
    watchdog = bool(re.fullmatch(r"\s*vector\s*\(\s*1\s*\)\s*", expr))
    if not has_threshold(expr) and not watchdog:
        out.append(
            finding(
                "medium",
                "expr.no_threshold",
                where,
                "alert expr has no comparison, so it fires whenever the series exists",
                "add a threshold such as '> 0.05' or wrap in absent()",
            )
        )
    if re.search(r"\birate\s*\(", strip_strings(expr)):
        out.append(
            finding("low", "expr.irate_in_alert", where, "irate() is spiky in alerts", "use rate() over 5m or more")
        )
    raw_for = rule.get("for")
    if raw_for is not None and parse_duration(raw_for) is None:
        out.append(finding("high", "duration.invalid", where, f"'for: {raw_for}' is not a valid duration", "e.g. 5m"))
    for_s = parse_duration(raw_for) if raw_for is not None else 0
    if not watchdog and for_s is not None:
        if not for_s:
            out.append(
                finding(
                    "medium",
                    "alert.missing_for",
                    where,
                    "no 'for' (or 'for: 0s'): one bad evaluation pages someone",
                    "add 'for: 5m' (or longer for non-urgent alerts)",
                )
            )
        elif for_s < interval:
            out.append(
                finding(
                    "low",
                    "alert.for_below_interval",
                    where,
                    f"'for: {raw_for}' is shorter than the evaluation interval ({int(interval)}s)",
                    "make 'for' at least two evaluation intervals",
                )
            )
    for key, value in labels.items():
        if "$value" in str(value) or ".Value" in str(value):
            out.append(
                finding(
                    "high",
                    "alert.value_in_labels",
                    where,
                    f"label '{key}' uses $value: every new value is a new alert (flapping, re-notifications)",
                    "move $value to an annotation",
                )
            )
        for m in re.finditer(r"\$labels\.([a-zA-Z_][a-zA-Z0-9_]*)", str(value)):
            if m.group(1) in HIGH_CARDINALITY:
                out.append(
                    finding(
                        "medium",
                        "alert.high_cardinality_label",
                        where,
                        f"label '{key}' copies high-cardinality label '{m.group(1)}'",
                        "keep identifiers in annotations, not alert labels",
                    )
                )
    sev = labels.get("severity")
    if sev is None:
        out.append(
            finding(
                "medium",
                "alert.missing_severity",
                where,
                "no 'severity' label, so Alertmanager cannot route it",
                "add labels.severity: critical|warning|info",
            )
        )
    elif str(sev).lower() not in opts.severities:
        out.append(
            finding(
                "low",
                "alert.unknown_severity",
                where,
                f"severity '{sev}' is not one of {', '.join(sorted(opts.severities))}",
                "use the values your Alertmanager routes match on (see --severities)",
            )
        )
    if not annotations.get("summary"):
        out.append(finding("low", "alert.missing_summary", where, "no 'summary' annotation", "one line with labels"))
    if not annotations.get("description"):
        out.append(
            finding(
                "info",
                "alert.missing_description",
                where,
                "no 'description' annotation",
                "say what is broken, the impact and current value ({{ $value }})",
            )
        )
    if not (annotations.get("runbook_url") or annotations.get("runbook")):
        critical = str(sev).lower() in ("critical", "page", "high")
        out.append(
            finding(
                "medium" if critical else "low",
                "alert.missing_runbook",
                where,
                "no runbook_url annotation",
                "link a runbook: what to check first, how to mitigate, who owns it",
            )
        )
    return out


def lint_doc(doc, opts, source="-") -> list[dict]:
    groups, _ = extract_groups(doc)
    out = []
    if not isinstance(groups, list):
        return [finding("high", "file.groups_not_list", source, "'groups' must be a list")]
    seen_groups = set()
    for gi, group in enumerate(groups):
        if not isinstance(group, dict):
            out.append(finding("high", "group.invalid", f"{source} groups[{gi}]", "group is not a mapping"))
            continue
        gname = group.get("name")
        gwhere = f"{source} group '{gname}'"
        if not gname:
            out.append(finding("high", "group.no_name", f"{source} groups[{gi}]", "group has no name"))
        elif gname in seen_groups:
            out.append(finding("high", "group.duplicate_name", gwhere, "duplicate group name (Prometheus rejects it)"))
        seen_groups.add(gname)
        interval = opts.eval_interval
        if group.get("interval") not in (None, ""):
            parsed = parse_duration(group["interval"])
            if parsed is None:
                out.append(finding("high", "duration.invalid", gwhere, f"interval '{group['interval']}' is invalid"))
            else:
                interval = parsed
        rules = group.get("rules") or []
        if not rules:
            out.append(finding("low", "group.empty", gwhere, "group has no rules"))
        seen_alerts = {}
        for ri, rule in enumerate(rules):
            rname = rule.get("alert") or rule.get("record") if isinstance(rule, dict) else None
            where = f"{gwhere} rule '{rname or ri}'"
            out += lint_rule(rule, where, interval, opts)
            if isinstance(rule, dict) and rule.get("alert"):
                key = (rule["alert"], json.dumps(rule.get("labels") or {}, sort_keys=True), str(rule.get("expr")))
                if key in seen_alerts:
                    out.append(finding("medium", "alert.duplicate", where, "same alert name, labels and expr twice"))
                seen_alerts[key] = ri
    return out


def iter_files(paths):
    for p in paths:
        if p == "-":
            yield "-", sys.stdin.read()
            continue
        path = Path(p)
        if path.is_dir():
            for f in sorted(path.rglob("*")):
                if f.suffix in (".yml", ".yaml", ".json") and f.is_file():
                    yield str(f), f.read_text(encoding="utf-8")
        else:
            yield str(path), path.read_text(encoding="utf-8")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("paths", nargs="+", help="rule files (.yml/.yaml/.json), directories, or - for stdin")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--fail-on", default="medium", choices=SEVERITIES + ["none"], help="exit 1 at this level")
    p.add_argument("--min-severity", default="info", choices=SEVERITIES, help="hide findings below this level")
    p.add_argument("--ignore", action="append", default=[], help="check id or prefix to skip (repeatable)")
    p.add_argument("--eval-interval", default="1m", help="global evaluation_interval (default 1m)")
    p.add_argument("--min-rate-window", default="1m", help="flag rate() windows shorter than this (default 1m)")
    p.add_argument(
        "--severities",
        default=",".join(sorted(KNOWN_SEVERITY_LABELS)),
        help="comma-separated severity label values your routing accepts",
    )
    args = p.parse_args(argv)
    args.eval_interval = parse_duration(args.eval_interval) or 60
    args.min_rate_window = parse_duration(args.min_rate_window) or 60
    args.severities = {s.strip().lower() for s in args.severities.split(",") if s.strip()}

    results = []
    try:
        for source, text in iter_files(args.paths):
            try:
                doc = load_yaml_or_json(text)
                findings = lint_doc(doc, args, source)
            except (YamlError, ValueError) as exc:
                if len(args.paths) == 1 and not Path(args.paths[0]).is_dir():
                    print(f"error: {source}: {exc}", file=sys.stderr)
                    return 2
                findings = [finding("high", "file.unreadable", source, str(exc))]
            rank = SEVERITIES.index(args.min_severity)
            findings = [
                f
                for f in findings
                if SEVERITIES.index(f["severity"]) >= rank and not any(f["check"].startswith(i) for i in args.ignore)
            ]
            results.append({"file": source, "findings": findings})
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    summary = {s: 0 for s in SEVERITIES}
    for r in results:
        for f in r["findings"]:
            summary[f["severity"]] += 1
    if args.json:
        print(json.dumps({"files": results, "summary": summary}, indent=2))
    else:
        for r in results:
            for f in sorted(r["findings"], key=lambda x: -SEVERITIES.index(x["severity"])):
                print(f"{f['severity'].upper():6} {f['check']}: {f['where']}: {f['message']}")
                if f["fix"]:
                    print(f"       -> {f['fix']}")
        total = sum(summary.values())
        print(f"\n{total} finding(s): " + ", ".join(f"{summary[s]} {s}" for s in reversed(SEVERITIES)))
    if args.fail_on == "none":
        return 0
    threshold = SEVERITIES.index(args.fail_on)
    return 1 if any(summary[s] for s in SEVERITIES[threshold:]) else 0


if __name__ == "__main__":
    sys.exit(main())
