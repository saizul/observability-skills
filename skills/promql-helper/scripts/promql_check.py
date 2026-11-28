#!/usr/bin/env python3
"""Check PromQL expressions for common mistakes, from the command line, text files, rule files or dashboards.

Finds histogram_quantile() without `le` or without rate(), rate() without a range or over an
aggregation, raw counters, short rate windows, unknown functions (typos), regex matchers that
should be equality, match-all selectors, divisions whose sides are grouped by different labels,
and very expensive subqueries. Static analysis only; never queries Prometheus.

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
FUNCTIONS = set(
    """abs absent absent_over_time acos acosh asin asinh atan atanh avg_over_time ceil changes clamp clamp_max
    clamp_min cos cosh count_over_time day_of_month day_of_week day_of_year days_in_month deg delta deriv exp floor
    histogram_avg histogram_count histogram_fraction histogram_quantile histogram_stddev histogram_stdvar
    histogram_sum holt_winters double_exponential_smoothing hour idelta increase info irate label_join label_replace
    last_over_time ln log10 log2 mad_over_time max_over_time min_over_time minute month pi predict_linear
    present_over_time quantile_over_time rad rate resets round scalar sgn sin sinh sort sort_by_label
    sort_by_label_desc sort_desc sqrt stddev_over_time stdvar_over_time sum_over_time tan tanh time timestamp
    vector year limitk limit_ratio""".split()
)
AGGREGATIONS = {
    "sum",
    "min",
    "max",
    "avg",
    "group",
    "stddev",
    "stdvar",
    "count",
    "count_values",
    "bottomk",
    "topk",
    "quantile",
}
KEYWORDS = {"by", "without", "on", "ignoring", "group_left", "group_right", "bool", "and", "or", "unless", "offset"}
RATE_FUNCS = ("rate", "irate", "increase")
COUNTER_OK_FUNCS = ("rate", "irate", "increase", "resets", "changes", "timestamp", "absent", "absent_over_time")
COUNTER_SUFFIXES = ("_total", "_count", "_sum", "_bucket", "_created")
DURATION_RE = re.compile(r"^(?:(\d+)y)?(?:(\d+)w)?(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?(?:(\d+)ms)?$")
DURATION_UNITS = [365 * 86400, 7 * 86400, 86400, 3600, 60, 1, 0.001]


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


def parse_duration(text: str) -> float | None:
    m = DURATION_RE.match(text.strip())
    if not text.strip() or not m or not any(m.groups()):
        return None
    return sum(int(g) * u for g, u in zip(m.groups(), DURATION_UNITS) if g is not None)


def strip_strings(expr: str) -> str:
    return re.sub(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|`[^`]*`', '""', expr)


def strip_comments(expr: str) -> str:
    return "\n".join(re.sub(r"#.*$", "", line) for line in strip_strings(expr).splitlines())


def matching_paren(text: str, open_idx: int) -> int:
    """Index of the bracket closing text[open_idx], or -1."""
    pairs = {"(": ")", "[": "]", "{": "}"}
    stack = []
    for i in range(open_idx, len(text)):
        ch = text[i]
        if ch in pairs:
            stack.append(pairs[ch])
        elif ch in ")]}":
            if not stack or stack.pop() != ch:
                return -1
            if not stack:
                return i
    return -1


def balanced(text: str) -> bool:
    stack = []
    pairs = {")": "(", "]": "[", "}": "{"}
    for ch in text:
        if ch in "([{":
            stack.append(ch)
        elif ch in pairs and (not stack or stack.pop() != pairs[ch]):
            return False
    return not stack


def calls(clean: str, names) -> list[tuple[str, int, int]]:
    """(name, start of args, end of args) for each call of one of names in the stripped expression."""
    out = []
    for m in re.finditer(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\s*\(", clean):
        if m.group(1) in names:
            end = matching_paren(clean, m.end() - 1)
            if end != -1:
                out.append((m.group(1), m.end(), end))
    return out


def split_top_level_args(text: str) -> list[str]:
    args, depth, cur = [], 0, []
    for ch in text:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            args.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    args.append("".join(cur))
    return [a.strip() for a in args]


def aggregation_grouping(side: str):
    """For an expression starting with an aggregation, return ('by'|'without'|'none', labels); else None."""
    s = side.strip()
    while s.startswith("(") and matching_paren(s, 0) == len(s) - 1:
        s = s[1:-1].strip()
    m = re.match(r"^([a-z_]+)\s*(by|without)?\s*(\(([^()]*)\))?\s*\(", s)
    if not m or m.group(1) not in AGGREGATIONS:
        return None
    if m.group(2):
        return m.group(2), frozenset(x.strip() for x in (m.group(4) or "").split(",") if x.strip())
    end = matching_paren(s, m.end() - 1)
    tail = s[end + 1 :] if end != -1 else ""
    t = re.match(r"^\s*(by|without)\s*\(([^()]*)\)", tail)
    if t:
        return t.group(1), frozenset(x.strip() for x in t.group(2).split(",") if x.strip())
    return "none", frozenset()


def top_level_split(clean: str, op: str) -> list[str]:
    parts, depth, cur = [], 0, []
    i = 0
    while i < len(clean):
        ch = clean[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if depth == 0 and ch == op:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


def finding(severity, check, message, fix=""):
    return {"severity": severity, "check": check, "message": message, "fix": fix}


def check_expr(expr: str, min_rate_window: float = 60.0) -> list[dict]:
    out = []
    clean = strip_comments(expr)
    if not clean.strip():
        return [finding("high", "expr.empty", "empty expression")]
    if not balanced(clean):
        return [finding("high", "expr.unbalanced", "unbalanced (), [] or {}", "fix the brackets")]

    for m in re.finditer(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\s*\(", clean):
        name = m.group(1)
        before = clean[: m.start()].rstrip()
        if name in FUNCTIONS or name in AGGREGATIONS or name in KEYWORDS:
            continue
        if re.search(r"\b(by|without|on|ignoring|group_left|group_right)\s*$", before):
            continue
        out.append(
            finding(
                "medium",
                "function.unknown",
                f"'{name}(' is not a PromQL function or aggregation",
                "check the spelling (e.g. histogram_quantile, rate, sum)",
            )
        )

    for name, start, end in calls(clean, RATE_FUNCS):
        inner = clean[start:end]
        if "[" not in inner:
            out.append(
                finding(
                    "high",
                    "rate.no_range",
                    f"{name}() needs a range vector, e.g. {name}(x[5m])",
                    "add a range like [5m] (Grafana: [$__rate_interval])",
                )
            )
        agg = re.match(r"\s*([a-z_]+)\s*(by|without)?\s*(\([^()]*\))?\s*\(", inner)
        if agg and agg.group(1) in AGGREGATIONS:
            out.append(
                finding(
                    "high",
                    "rate.of_aggregation",
                    f"{name}({agg.group(1)}(...)) aggregates before rating: counter resets are lost "
                    "(and without a subquery it is a syntax error)",
                    f"use {agg.group(1)}({name}(x[5m])): rate first, then aggregate",
                )
            )
        rng = re.search(r"\[([0-9a-z]+)(?::[0-9a-z]*)?\]\s*(offset\s+-?[0-9a-z]+\s*)?$", inner)
        if rng:
            seconds = parse_duration(rng.group(1))
            if seconds is not None and seconds < min_rate_window:
                out.append(
                    finding(
                        "medium",
                        "rate.short_window",
                        f"{name}() over [{rng.group(1)}] is shorter than {int(min_rate_window)}s",
                        "use at least 4x the scrape interval; in Grafana use [$__rate_interval]",
                    )
                )
        metric = re.match(r"\s*([a-zA-Z_:][a-zA-Z0-9_:]*)\s*[\[{]", inner)
        if metric and metric.group(1) not in AGGREGATIONS and not metric.group(1).endswith(COUNTER_SUFFIXES):
            out.append(
                finding(
                    "low",
                    "rate.on_non_counter",
                    f"{name}() on '{metric.group(1)}', which does not look like a counter",
                    "rate() is for counters (*_total); for gauges use deriv(), delta() or avg_over_time()",
                )
            )

    for _, start, end in calls(clean, {"histogram_quantile"}):
        args = split_top_level_args(clean[start:end])
        if len(args) != 2:
            out.append(finding("high", "histogram_quantile.args", "histogram_quantile takes (quantile, buckets)"))
            continue
        try:
            q = float(args[0])
            if not 0 <= q <= 1:
                out.append(
                    finding("high", "histogram_quantile.quantile", f"quantile {q} is outside 0..1", "use 0.99, not 99")
                )
        except ValueError:
            pass
        inner = args[1]
        grouping = aggregation_grouping(inner)
        if grouping is not None and "_bucket" in inner:  # native histograms have no le label
            kind, labels = grouping
            if (kind in ("by", "none") and "le" not in labels) or (kind == "without" and "le" in labels):
                out.append(
                    finding(
                        "high",
                        "histogram_quantile.missing_le",
                        "the aggregation inside histogram_quantile() drops the 'le' label",
                        "keep it: sum by (le) (rate(x_bucket[5m])) or sum by (le, job) (...)",
                    )
                )
        if "_bucket" in inner and not re.search(r"\b(rate|irate|increase)\s*\(", inner):
            out.append(
                finding(
                    "medium",
                    "histogram_quantile.no_rate",
                    "histogram_quantile() over raw bucket counters gives the quantile since process start",
                    "wrap the buckets in rate(x_bucket[5m])",
                )
            )

    # raw counters outside rate-like functions
    reduced = clean
    for _ in range(10):
        new = re.sub(r"\b(?:" + "|".join(COUNTER_OK_FUNCS) + r")\s*\([^()]*\)", "0", reduced)
        if new == reduced:
            break
        reduced = new
    reduced = re.sub(r"\b(by|without|on|ignoring|group_left|group_right)\s*\([^()]*\)", "", reduced)
    reduced = re.sub(r"\{[^{}]*\}", "", reduced)
    for m in re.finditer(r"\b([a-zA-Z_:][a-zA-Z0-9_:]*_total)\b(?!\s*\()", reduced):
        out.append(
            finding(
                "low",
                "counter.raw",
                f"counter '{m.group(1)}' used without rate()/increase()",
                "raw counters only go up and reset on restart; use rate() or increase()",
            )
        )
        break

    for m in re.finditer(r'([a-zA-Z_][a-zA-Z0-9_]*)\s*=~\s*"((?:[^"\\]|\\.)*)"', expr):
        label, value = m.group(1), m.group(2)
        if value in (".*", ""):
            out.append(
                finding(
                    "low",
                    "regex.match_all",
                    f'{label}=~"{value}" matches everything, including series without the label',
                    'drop the matcher, or use =~".+" to require the label',
                )
            )
        elif label == "__name__":
            out.append(finding("low", "selector.name_regex", "regex on __name__ scans many series", "name the metric"))
        elif not re.search(r"[.*+?()\[\]{}|^$\\]", value) and "$" not in value:
            out.append(
                finding(
                    "info", "regex.no_metachar", f'{label}=~"{value}" has no regex characters', f'use {label}="..."'
                )
            )

    for m in re.finditer(r"\[([0-9a-z]+):([0-9a-z]+)\]", clean):
        rng, step = parse_duration(m.group(1)), parse_duration(m.group(2))
        if rng and step and rng / step >= 1440:
            out.append(
                finding(
                    "low",
                    "subquery.expensive",
                    f"subquery [{m.group(1)}:{m.group(2)}] evaluates {int(rng / step)} steps per point",
                    "use a recording rule, or a coarser step",
                )
            )

    if not re.search(r"\b(on|ignoring)\s*\(", clean):
        for op in ("/", "*"):
            parts = top_level_split(clean, op)
            if len(parts) != 2:
                continue
            left, right = aggregation_grouping(parts[0]), aggregation_grouping(parts[1])
            if left and right and left != right and left[0] != "without" and right[0] != "without":
                out.append(
                    finding(
                        "medium",
                        "binary.mismatched_grouping",
                        f"'{op}' between aggregations grouped by {sorted(left[1]) or '()'} and "
                        f"{sorted(right[1]) or '()'}: series only match on identical label sets",
                        "group both sides by the same labels, or use on(...)/ignoring(...) with group_left",
                    )
                )
    return out


def looks_like_logql(target: dict) -> bool:
    ds = target.get("datasource")
    if isinstance(ds, dict) and ds.get("type") and ds.get("type") != "prometheus":
        return True
    return bool(re.search(r"\|[=~]|\|\s*(json|logfmt|pattern|regexp|line_format|unwrap)\b", target.get("expr", "")))


def exprs_from_doc(doc, source: str) -> list[tuple[str, str]]:
    """Find PromQL in rule files, PrometheusRule CRDs, /api/v1/rules JSON and Grafana dashboards."""
    found = []

    def walk(node, path):
        if isinstance(node, dict):
            if (
                isinstance(node.get("expr"), str)
                and ("alert" in node or "record" in node or "refId" in node)
                and not looks_like_logql(node)
            ):
                label = node.get("alert") or node.get("record") or f"{path} refId {node.get('refId')}"
                found.append((f"{source}: {label}", node["expr"]))
            elif isinstance(node.get("query"), str) and node.get("type") in ("alerting", "recording"):
                found.append((f"{source}: {node.get('name')}", node["query"]))
            for k, v in node.items():
                title = node.get("title") if isinstance(node.get("title"), str) else None
                walk(v, f"panel '{title}'" if title and k == "targets" else path)
        elif isinstance(node, list):
            for item in node:
                walk(item, path)

    walk(doc, "")
    return found


def exprs_from_text(text: str, source: str) -> list[tuple[str, str]]:
    blocks, cur, start = [], [], 1
    for n, line in enumerate(text.splitlines() + [""], 1):
        if not line.strip():
            if cur:
                blocks.append((f"{source}:{start}", "\n".join(cur)))
            cur = []
            start = n + 1
            continue
        if line.lstrip().startswith("#") and not cur:
            start = n + 1
            continue
        cur.append(line)
    return blocks


def collect(paths, exprs) -> list[tuple[str, str]]:
    items = [(f"--expr {i + 1}", e) for i, e in enumerate(exprs)]
    for p in paths:
        if p == "-":
            items += exprs_from_text(sys.stdin.read(), "stdin")
            continue
        files = sorted(f for f in Path(p).rglob("*") if f.is_file()) if Path(p).is_dir() else [Path(p)]
        for f in files:
            text = f.read_text(encoding="utf-8")
            if f.suffix in (".json", ".yml", ".yaml"):
                items += exprs_from_doc(load_yaml_or_json(text), str(f))
            elif f.suffix in (".promql", ".txt", ".prom", "") or not Path(p).is_dir():
                items += exprs_from_text(text, str(f))
    return items


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("paths", nargs="*", help=".promql/.txt (blank line between expressions), rule YAML/JSON, dashboards")
    p.add_argument("-e", "--expr", action="append", default=[], help="expression to check (repeatable)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--fail-on", default="medium", choices=SEVERITIES + ["none"], help="exit 1 at this level")
    p.add_argument("--min-severity", default="info", choices=SEVERITIES, help="hide findings below this level")
    p.add_argument("--ignore", action="append", default=[], help="check id or prefix to skip (repeatable)")
    p.add_argument("--min-rate-window", default="1m", help="flag rate() windows shorter than this (default 1m)")
    args = p.parse_args(argv)
    if not args.paths and not args.expr:
        p.error("give --expr or at least one path")
    window = parse_duration(args.min_rate_window) or 60
    try:
        items = collect(args.paths, args.expr)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    rank = SEVERITIES.index(args.min_severity)
    results = []
    summary = {s: 0 for s in SEVERITIES}
    for source, expr in items:
        fs = [
            f
            for f in check_expr(expr, window)
            if SEVERITIES.index(f["severity"]) >= rank and not any(f["check"].startswith(i) for i in args.ignore)
        ]
        for f in fs:
            summary[f["severity"]] += 1
        results.append({"source": source, "expr": expr, "findings": fs})
    if args.json:
        print(json.dumps({"expressions": results, "summary": summary}, indent=2))
    else:
        for r in results:
            if not r["findings"]:
                continue
            one_line = " ".join(r["expr"].split())
            print(f"{r['source']}: {one_line[:140]}")
            for f in r["findings"]:
                print(f"  {f['severity'].upper():6} {f['check']}: {f['message']}")
                if f["fix"]:
                    print(f"         -> {f['fix']}")
        total = sum(summary.values())
        print(
            f"\n{len(results)} expression(s), {total} finding(s): "
            + ", ".join(f"{summary[s]} {s}" for s in reversed(SEVERITIES))
        )
    if args.fail_on == "none":
        return 0
    return 1 if any(summary[s] for s in SEVERITIES[SEVERITIES.index(args.fail_on) :]) else 0


if __name__ == "__main__":
    sys.exit(main())
