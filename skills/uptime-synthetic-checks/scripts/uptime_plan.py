#!/usr/bin/env python3
"""Review an uptime / synthetic check plan and generate Prometheus Blackbox Exporter config from it.

The plan (YAML or JSON) lists checks with url/target, type (http, tcp, icmp, dns), interval,
timeout, regions, alert_after, expected status/keyword, TLS expiry days, owner and runbook.
`lint` reports timeouts longer than the interval, single-region checks, alert-on-first-failure,
missing content assertions and TLS expiry checks, slow detection versus the SLO, internal hosts
probed from public regions, duplicate names and plain HTTP. `blackbox` prints blackbox.yml
modules, Prometheus scrape configs and alert rules for the plan. Never probes anything itself.

Exit codes: 0 = ok, 1 = findings at or above --fail-on (lint), 2 = unreadable plan.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

SEVERITIES = ["info", "low", "medium", "high"]
TYPES = {"http", "tcp", "icmp", "dns"}
DURATION_RE = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$")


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


def seconds(value, default=None):
    if value is None:
        return default
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    m = DURATION_RE.match(str(value).strip())
    if not str(value).strip() or not m or not any(m.groups()):
        raise ValueError(f"invalid duration '{value}' (use 30s, 1m, 5m)")
    h, mi, s = (int(g or 0) for g in m.groups())
    return float(h * 3600 + mi * 60 + s)


def fmt_s(value: float) -> str:
    value = int(value)
    if value % 60 == 0 and value >= 60:
        return f"{value // 60}m"
    return f"{value}s"


def host_of(check: dict) -> str:
    target = str(check.get("url") or check.get("target") or "")
    if "://" in target:
        return urlparse(target).hostname or ""
    return target.rsplit(":", 1)[0] if target.count(":") == 1 else target


def is_internal(host: str) -> bool:
    if not host:
        return False
    if host in ("localhost",) or host.endswith((".local", ".internal", ".lan", ".svc", ".cluster.local", ".corp")):
        return True
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local


def normalise(plan) -> tuple[dict, list[dict]]:
    if not isinstance(plan, dict) or not isinstance(plan.get("checks"), list):
        raise ValueError("plan must be a mapping with a 'checks' list")
    defaults = plan.get("defaults") or {}
    checks = []
    for i, raw in enumerate(plan["checks"]):
        if not isinstance(raw, dict):
            raise ValueError(f"checks[{i}] is not a mapping")
        c = {**defaults, **raw}
        if "type" not in c:
            url = str(c.get("url") or "")
            c["type"] = "http" if url.startswith(("http://", "https://")) else "tcp"
        c.setdefault("name", c.get("url") or c.get("target") or f"check-{i}")
        checks.append(c)
    return plan, checks


def finding(severity, check, where, message, fix=""):
    return {"severity": severity, "check": check, "where": where, "message": message, "fix": fix}


def lint(plan) -> list[dict]:
    plan, checks = normalise(plan)
    out = []
    names = {}
    for c in checks:
        name = str(c["name"])
        where = f"check '{name}'"
        if name in names:
            out.append(finding("high", "check.duplicate_name", where, "duplicate check name", "names must be unique"))
        names[name] = True
        ctype = str(c.get("type")).lower()
        if ctype not in TYPES:
            out.append(finding("high", "check.unknown_type", where, f"type '{ctype}' (use http, tcp, icmp, dns)"))
            continue
        if ctype == "http":
            target = c.get("url")
        elif ctype == "dns":
            target = c.get("query_name") or c.get("target")
        else:
            target = c.get("target") or c.get("url")
        if not target:
            out.append(finding("high", "check.no_target", where, "no url/target"))
            continue
        try:
            interval = seconds(c.get("interval"), 60.0)
            timeout = seconds(c.get("timeout"), 10.0)
        except ValueError as exc:
            out.append(finding("high", "duration.invalid", where, str(exc)))
            continue
        if timeout >= interval:
            out.append(
                finding(
                    "high",
                    "check.timeout_ge_interval",
                    where,
                    f"timeout {fmt_s(timeout)} >= interval {fmt_s(interval)}: probes overlap",
                    "keep timeout well below the interval (e.g. 10s for 60s)",
                )
            )
        regions = c.get("regions") or []
        if isinstance(regions, str):
            regions = [regions]
        if len(regions) < 2:
            out.append(
                finding(
                    "medium",
                    "check.single_region",
                    where,
                    f"probed from {len(regions)} location(s): a network blip there looks like an outage",
                    "probe from 2-3 regions and alert when most fail",
                )
            )
        alert_after = int(c.get("alert_after") or 1)
        if alert_after < 2 and interval < 300:
            out.append(
                finding(
                    "low",
                    "check.alert_on_first_failure",
                    where,
                    "alerts on the first failed probe (noisy)",
                    "alert after 2-3 consecutive failures, or when most regions fail",
                )
            )
        detect = interval * alert_after
        slo = c.get("slo")
        if slo is not None:
            target_f = float(str(slo).rstrip("%"))
            target_f = target_f / 100 if target_f > 1 else target_f
            budget_s = (1 - target_f) * 30 * 86400
            if detect > 0.1 * budget_s:
                out.append(
                    finding(
                        "medium",
                        "check.slow_detection",
                        where,
                        f"needs ~{fmt_s(detect)} to alert; that is {detect / budget_s:.0%} of the monthly error budget "
                        f"({fmt_s(budget_s)} for {target_f * 100:g}%)",
                        "shorten the interval or alert_after",
                    )
                )
        elif interval > 300 and str(c.get("tier", "")).lower() in ("critical", "tier1", "1"):
            out.append(finding("medium", "check.slow_detection", where, f"critical check runs every {fmt_s(interval)}"))
        host = host_of(c)
        public = [r for r in regions if not str(r).lower().startswith("private")]
        if is_internal(host) and (public or not regions):
            out.append(
                finding(
                    "medium",
                    "check.internal_target",
                    where,
                    f"'{host}' is an internal address; public probe locations cannot reach it",
                    "run a private probe (blackbox exporter inside the network) for internal targets",
                )
            )
        if ctype == "http":
            url = str(target)
            if url.startswith("http://") and not is_internal(host) and not c.get("expect_redirect"):
                out.append(
                    finding(
                        "low",
                        "check.plain_http",
                        where,
                        "plain HTTP URL",
                        "probe https://, and add a separate check that http:// redirects (expect_redirect: true)",
                    )
                )
            if not (c.get("keyword") or c.get("expect_body") or c.get("expect_json")):
                out.append(
                    finding(
                        "low",
                        "check.no_content_assertion",
                        where,
                        "only the status code is checked: an error page with 200 passes",
                        "add keyword: a string only the healthy page contains",
                    )
                )
            if url.startswith("https://") and not c.get("tls_expiry_days"):
                out.append(
                    finding(
                        "low",
                        "check.no_tls_expiry",
                        where,
                        "no certificate expiry alert",
                        "set tls_expiry_days: 14 (alert before the certificate expires)",
                    )
                )
            if str(c.get("method", "GET")).upper() not in ("GET", "HEAD") and not c.get("allow_side_effects"):
                out.append(
                    finding(
                        "medium",
                        "check.side_effects",
                        where,
                        f"{c.get('method')} every {fmt_s(interval)} may create data",
                        "use a read-only health endpoint, or set allow_side_effects: true with a test account",
                    )
                )
        if not c.get("owner"):
            out.append(finding("low", "check.no_owner", where, "no owner", "who gets paged?"))
        if not c.get("runbook"):
            out.append(finding("info", "check.no_runbook", where, "no runbook link"))
    return out


def to_yaml(obj, indent=0) -> str:
    pad = "  " * indent
    if isinstance(obj, dict):
        if not obj:
            return pad + "{}\n"
        out = ""
        for k, v in obj.items():
            if isinstance(v, (dict, list)) and v:
                out += f"{pad}{k}:\n" + to_yaml(v, indent + 1)
            else:
                out += f"{pad}{k}: {scalar(v)}\n"
        return out
    if isinstance(obj, list):
        out = ""
        for v in obj:
            if isinstance(v, dict) and v:
                body = to_yaml(v, indent + 1)
                out += pad + "- " + body[len(pad) + 2 :]
            elif isinstance(v, list) and v:
                out += pad + "-\n" + to_yaml(v, indent + 1)
            else:
                out += f"{pad}- {scalar(v)}\n"
        return out
    return pad + scalar(obj) + "\n"


def scalar(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (dict, list)):
        return "{}" if isinstance(v, dict) else "[]"
    s = str(v)
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_./-]*", s) and s.lower() not in (
        "true",
        "false",
        "null",
        "yes",
        "no",
        "on",
        "off",
    ):
        return s
    return json.dumps(s)


def re2_escape(text: str) -> str:
    """Escape regex metacharacters only (Go RE2 rejects escapes such as '\\ ')."""
    return re.sub(r"([\\.+*?()|\[\]{}^$])", r"\\\1", text)


def module_name(c: dict) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", str(c["name"]).lower()).strip("_")


def blackbox(plan) -> dict:
    """Return {'modules', 'scrape', 'rules'} YAML texts."""
    plan, checks = normalise(plan)
    modules = {}
    scrapes = []
    rules = []
    exporter = plan.get("exporter_address", "blackbox-exporter:9115")
    for c in checks:
        mod = module_name(c)
        ctype = str(c.get("type")).lower()
        timeout = fmt_s(seconds(c.get("timeout"), 10.0))
        if ctype == "http":
            http = {
                "method": str(c.get("method", "GET")).upper(),
                "valid_status_codes": [int(x) for x in (c.get("expect_status") or [200])]
                if isinstance(c.get("expect_status"), list)
                else [int(c.get("expect_status") or 200)],
                "preferred_ip_protocol": "ip4",
                "follow_redirects": not c.get("expect_redirect"),
            }
            if str(c.get("url", "")).startswith("https://"):
                http["fail_if_not_ssl"] = True
            if c.get("keyword"):
                http["fail_if_body_not_matches_regexp"] = [re2_escape(str(c["keyword"]))]
            modules[mod] = {"prober": "http", "timeout": timeout, "http": http}
            target = c["url"]
        elif ctype == "tcp":
            tcp = {"preferred_ip_protocol": "ip4"}
            if c.get("tls"):
                tcp["tls"] = True
            modules[mod] = {"prober": "tcp", "timeout": timeout, "tcp": tcp}
            target = c.get("target") or c.get("url")
        elif ctype == "icmp":
            modules[mod] = {"prober": "icmp", "timeout": timeout, "icmp": {"preferred_ip_protocol": "ip4"}}
            target = c.get("target")
        else:
            modules[mod] = {
                "prober": "dns",
                "timeout": timeout,
                "dns": {"query_name": c.get("query_name") or host_of(c), "query_type": c.get("query_type") or "A"},
            }
            target = c.get("resolver") or "1.1.1.1:53"
        interval = seconds(c.get("interval"), 60.0)
        scrapes.append(
            {
                "job_name": f"blackbox_{mod}",
                "metrics_path": "/probe",
                "scrape_interval": fmt_s(interval),
                "scrape_timeout": timeout,
                "params": {"module": [mod]},
                "static_configs": [{"targets": [target], "labels": {"check": str(c["name"])}}],
                "relabel_configs": [
                    {"source_labels": ["__address__"], "target_label": "__param_target"},
                    {"source_labels": ["__param_target"], "target_label": "instance"},
                    {"target_label": "__address__", "replacement": exporter},
                ],
            }
        )
        alert_after = int(c.get("alert_after") or 2)
        sev = c.get("severity") or "critical"
        annotations = {
            "summary": f"{c['name']} is down ({{{{ $labels.instance }}}})",
            "description": f"Probe failing for {fmt_s(interval * alert_after)} from this probe location.",
            "runbook_url": c.get("runbook") or "https://example.com/runbooks/uptime",
        }
        rules.append(
            {
                "alert": "EndpointDown",
                "expr": f'probe_success{{job="blackbox_{mod}"}} == 0',
                "for": fmt_s(interval * max(alert_after - 1, 1)),
                "labels": {"severity": sev, "check": str(c["name"])},
                "annotations": annotations,
            }
        )
        if c.get("tls_expiry_days") and str(c.get("url", "")).startswith("https://"):
            days = int(c["tls_expiry_days"])
            rules.append(
                {
                    "alert": "TLSCertificateExpiringSoon",
                    "expr": f'(probe_ssl_earliest_cert_expiry{{job="blackbox_{mod}"}} - time()) / 86400 < {days}',
                    "for": "1h",
                    "labels": {"severity": "warning", "check": str(c["name"])},
                    "annotations": {
                        "summary": f"TLS certificate for {c['name']} expires in less than {days} days",
                        "description": "Expires in {{ $value | humanize }} days. Renew it or fix automatic renewal.",
                        "runbook_url": c.get("runbook") or "https://example.com/runbooks/tls",
                    },
                }
            )
    return {
        "modules": "# ---- blackbox.yml (Blackbox Exporter modules) ----\n" + to_yaml({"modules": modules}),
        "scrape": "# ---- prometheus.yml: add under scrape_configs ----\n" + to_yaml({"scrape_configs": scrapes}),
        "rules": "# ---- uptime-rules.yml (Prometheus rule file) ----\n"
        + to_yaml({"groups": [{"name": "uptime", "rules": rules}]}),
    }


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("command", choices=["lint", "blackbox"], help="lint the plan, or print Blackbox Exporter config")
    p.add_argument("plan", help="plan file (.yml/.yaml/.json) or - for stdin")
    p.add_argument("--json", action="store_true", help="print JSON (lint)")
    p.add_argument("--fail-on", default="medium", choices=SEVERITIES + ["none"], help="exit 1 at this level (lint)")
    p.add_argument("--section", choices=["modules", "scrape", "rules"], help="print only one part (blackbox)")
    args = p.parse_args(argv)
    try:
        text = sys.stdin.read() if args.plan == "-" else Path(args.plan).read_text(encoding="utf-8")
        plan = load_yaml_or_json(text)
        if args.command == "blackbox":
            parts = blackbox(plan)
            keys = [args.section] if args.section else ["modules", "scrape", "rules"]
            print("\n".join(parts[k] for k in keys), end="")
            return 0
        findings = lint(plan)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    summary = {s: sum(1 for f in findings if f["severity"] == s) for s in SEVERITIES}
    if args.json:
        print(json.dumps({"findings": findings, "summary": summary}, indent=2))
    else:
        for f in sorted(findings, key=lambda x: -SEVERITIES.index(x["severity"])):
            print(f"{f['severity'].upper():6} {f['check']}: {f['where']}: {f['message']}")
            if f["fix"]:
                print(f"       -> {f['fix']}")
        print(f"\n{len(findings)} finding(s): " + ", ".join(f"{summary[s]} {s}" for s in reversed(SEVERITIES)))
    if args.fail_on == "none":
        return 0
    return 1 if any(summary[s] for s in SEVERITIES[SEVERITIES.index(args.fail_on) :]) else 0


if __name__ == "__main__":
    sys.exit(main())
