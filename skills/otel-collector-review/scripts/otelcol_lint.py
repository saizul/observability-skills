#!/usr/bin/env python3
"""Review OpenTelemetry Collector configuration (config.yaml or JSON) for wiring, safety and reliability problems.

Checks: components used in pipelines but not defined, defined but unused, pipelines without
receivers/exporters, connectors used on one side only, missing or misplaced memory_limiter and
batch processors, memory_limiter without limits, removed `logging` exporter, debug exporter at
detailed verbosity, receivers bound to 0.0.0.0, TLS disabled or verification skipped towards
remote endpoints, hard-coded secrets in headers or auth settings (values never printed), disabled
retry/queue on exporters, extensions not enabled, no health_check. Read-only and offline.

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
SECTIONS = ("receivers", "processors", "exporters", "connectors", "extensions")
SECRET_KEYS = re.compile(
    r"(?i)^(authorization|x-api-key|api[-_]?key|apikey|token|bearer_token|password|client_secret|secret|"
    r"x-honeycomb-team|dd-api-key|signoz-access-token|x-scope-orgid-token|private_key)$"
)
ENV_REF = re.compile(r"\$\{(?:env:)?[A-Za-z_][A-Za-z0-9_]*(?::-[^}]*)?\}|^\$[A-Za-z_][A-Za-z0-9_]*$|\$\{file:")
SAMPLERS = ("tail_sampling", "probabilistic_sampler", "filter", "groupbytrace")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "[::1]")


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


def finding(severity, check, where, message, fix=""):
    return {"severity": severity, "check": check, "where": where, "message": message, "fix": fix}


def ctype(component_id: str) -> str:
    return str(component_id).split("/", 1)[0]


def endpoint_host(endpoint: str) -> str:
    e = str(endpoint)
    if "://" in e:
        e = e.split("://", 1)[1]
    e = e.split("/", 1)[0]
    if e.startswith("["):
        return e[1 : e.find("]")] if "]" in e else e
    return e.rsplit(":", 1)[0] if ":" in e else e


def walk(node, path=""):
    if isinstance(node, dict):
        for k, v in node.items():
            p = f"{path}.{k}" if path else str(k)
            yield p, k, v
            yield from walk(v, p)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, f"{path}[{i}]")


def lint(cfg) -> list[dict]:
    if not isinstance(cfg, dict):
        raise ValueError("collector config must be a mapping")
    out = []
    defined = {s: dict(cfg.get(s) or {}) if isinstance(cfg.get(s) or {}, dict) else {} for s in SECTIONS}
    service = cfg.get("service")
    if not isinstance(service, dict):
        return [finding("high", "service.missing", "service", "no 'service' section: nothing runs")]
    pipelines = service.get("pipelines") or {}
    if not isinstance(pipelines, dict) or not pipelines:
        out.append(finding("high", "service.no_pipelines", "service.pipelines", "no pipelines defined"))
        pipelines = {}

    used = {s: set() for s in ("receivers", "processors", "exporters")}
    connector_as_exporter, connector_as_receiver = set(), set()
    for pname, pipe in pipelines.items():
        where = f"service.pipelines.{pname}"
        if ctype(pname) not in ("traces", "metrics", "logs", "profiles"):
            out.append(
                finding(
                    "high", "pipeline.bad_type", where, f"pipeline type '{ctype(pname)}' is not traces/metrics/logs"
                )
            )
        pipe = pipe or {}
        for role in ("receivers", "processors", "exporters"):
            ids = pipe.get(role) or []
            if not isinstance(ids, list):
                out.append(finding("high", "pipeline.not_list", where, f"{role} must be a list"))
                continue
            if len(set(ids)) != len(ids):
                out.append(
                    finding("medium", "pipeline.duplicate_component", where, f"a component is listed twice in {role}")
                )
            for cid in ids:
                if role != "processors" and cid in defined["connectors"]:
                    (connector_as_exporter if role == "exporters" else connector_as_receiver).add(cid)
                    continue
                used[role].add(cid)
                if cid not in defined[role]:
                    out.append(
                        finding(
                            "high",
                            "component.undefined",
                            where,
                            f"{role[:-1]} '{cid}' is used but not defined under '{role}:'",
                            f"define it under {role}: or fix the name",
                        )
                    )
        if not pipe.get("receivers"):
            out.append(finding("high", "pipeline.no_receivers", where, "pipeline has no receivers"))
        if not pipe.get("exporters"):
            out.append(finding("high", "pipeline.no_exporters", where, "pipeline has no exporters"))
        procs = [str(x) for x in pipe.get("processors") or []]
        types = [ctype(x) for x in procs]
        if "memory_limiter" not in types:
            out.append(
                finding(
                    "medium",
                    "processor.no_memory_limiter",
                    where,
                    "no memory_limiter: a traffic spike can OOM-kill the collector",
                    "add memory_limiter as the first processor",
                )
            )
        elif types[0] != "memory_limiter":
            out.append(
                finding(
                    "medium",
                    "processor.memory_limiter_not_first",
                    where,
                    "memory_limiter is not the first processor",
                    "move it first so it can refuse data before other processors buffer it",
                )
            )
        if "batch" not in types:
            exporters_batch = any(
                isinstance(defined["exporters"].get(e), dict)
                and isinstance((defined["exporters"][e] or {}).get("sending_queue"), dict)
                and (defined["exporters"][e]["sending_queue"].get("batch") is not None)
                for e in pipe.get("exporters") or []
            )
            if not exporters_batch:
                out.append(
                    finding(
                        "low",
                        "processor.no_batch",
                        where,
                        "no batching: one export request per incoming request",
                        "add the batch processor (or exporter sending_queue batching in newer collectors)",
                    )
                )
        else:
            bi = types.index("batch")
            late = [t for t in types[bi + 1 :] if t in SAMPLERS or t == "memory_limiter"]
            if late:
                out.append(
                    finding(
                        "low",
                        "processor.batch_order",
                        where,
                        f"batch runs before {', '.join(late)}",
                        "put batch after memory_limiter, sampling and filtering processors",
                    )
                )

    for cid in sorted(connector_as_exporter ^ connector_as_receiver):
        side = "exporter" if cid in connector_as_exporter else "receiver"
        out.append(
            finding(
                "high",
                "connector.one_sided",
                f"connectors.{cid}",
                f"connector used only as {side}; it must be an exporter in one pipeline and a receiver in another",
            )
        )
    for role in ("receivers", "processors", "exporters"):
        for cid in sorted(defined[role]):
            if cid not in used[role]:
                out.append(
                    finding("low", "component.unused", f"{role}.{cid}", f"{role[:-1]} '{cid}' is defined but not used")
                )
    for cid in sorted(defined["connectors"]):
        if cid not in connector_as_exporter and cid not in connector_as_receiver:
            out.append(finding("low", "component.unused", f"connectors.{cid}", f"connector '{cid}' is not used"))

    enabled_ext = [str(x) for x in service.get("extensions") or []]
    for ext in enabled_ext:
        if ext not in defined["extensions"]:
            out.append(
                finding("high", "component.undefined", "service.extensions", f"extension '{ext}' is not defined")
            )
    for ext in sorted(defined["extensions"]):
        if ext not in enabled_ext:
            out.append(
                finding(
                    "low",
                    "extension.not_enabled",
                    f"extensions.{ext}",
                    f"extension '{ext}' is configured but not listed in service.extensions",
                )
            )
    if not any(ctype(e) == "health_check" for e in enabled_ext):
        out.append(
            finding(
                "low",
                "extension.no_health_check",
                "service.extensions",
                "no health_check extension: Kubernetes/load balancer probes have nothing to call",
                "add health_check (endpoint localhost:13133 or ${env:MY_POD_IP}:13133)",
            )
        )

    for pid, conf in defined["processors"].items():
        if ctype(pid) == "memory_limiter":
            conf = conf or {}
            if not any(k in conf for k in ("limit_mib", "limit_percentage")):
                out.append(
                    finding(
                        "medium",
                        "memory_limiter.no_limit",
                        f"processors.{pid}",
                        "memory_limiter without limit_mib or limit_percentage",
                        "set limit_percentage: 80 and spike_limit_percentage: 25 (with a container memory limit)",
                    )
                )
            if "check_interval" not in conf:
                out.append(
                    finding(
                        "medium",
                        "memory_limiter.no_check_interval",
                        f"processors.{pid}",
                        "no check_interval",
                        "check_interval: 1s",
                    )
                )

    for eid, conf in defined["exporters"].items():
        conf = conf if isinstance(conf, dict) else {}
        where = f"exporters.{eid}"
        if ctype(eid) == "logging":
            out.append(
                finding(
                    "medium",
                    "exporter.logging_removed",
                    where,
                    "the 'logging' exporter was removed",
                    "use the 'debug' exporter",
                )
            )
        if ctype(eid) == "debug" and str(conf.get("verbosity", "basic")) == "detailed" and eid in used["exporters"]:
            out.append(
                finding(
                    "low",
                    "exporter.debug_detailed",
                    where,
                    "debug exporter at verbosity: detailed logs every span/metric/log",
                    "use basic, or remove it from production pipelines",
                )
            )
        for key in ("retry_on_failure", "sending_queue"):
            sub = conf.get(key)
            if isinstance(sub, dict) and sub.get("enabled") is False:
                out.append(
                    finding(
                        "low",
                        f"exporter.{key}_disabled",
                        where,
                        f"{key} is disabled: data is dropped on the first backend error",
                        "leave it enabled; size the queue for your outage tolerance",
                    )
                )
        endpoint = conf.get("endpoint")
        tls = conf.get("tls") if isinstance(conf.get("tls"), dict) else {}
        remote = endpoint and endpoint_host(endpoint) not in LOCAL_HOSTS and not str(endpoint).startswith("${")
        if tls.get("insecure_skip_verify") is True:
            out.append(
                finding(
                    "high",
                    "tls.skip_verify",
                    where,
                    "insecure_skip_verify: true accepts any certificate",
                    "trust the right CA with tls.ca_file instead",
                )
            )
        if remote and (tls.get("insecure") is True or str(endpoint).startswith("http://")):
            host = endpoint_host(endpoint)
            cluster_local = "." not in host or host.endswith((".svc", ".svc.cluster.local", ".local"))
            out.append(
                finding(
                    "low" if cluster_local else "medium",
                    "tls.disabled",
                    where,
                    f"telemetry to '{endpoint_host(endpoint)}' is sent without TLS",
                    "enable TLS (remove insecure: true / use https) unless this stays inside a trusted network",
                )
            )

    for rid, conf in defined["receivers"].items():
        for path, key, value in walk(conf or {}, f"receivers.{rid}"):
            if key == "endpoint" and isinstance(value, str):
                host = endpoint_host(value)
                if host in ("0.0.0.0", "", "::", "[::]") or value.startswith(":"):
                    out.append(
                        finding(
                            "low",
                            "receiver.binds_all_interfaces",
                            path,
                            f"listens on all interfaces ({value})",
                            "containers: ${env:MY_POD_IP}:port; elsewhere localhost or a firewall rule",
                        )
                    )

    for path, key, value in walk(cfg):
        if isinstance(value, str) and SECRET_KEYS.match(str(key)) and value.strip() and not ENV_REF.search(value):
            out.append(
                finding(
                    "high",
                    "secret.hardcoded",
                    path,
                    "secret value written into the config (value hidden)",
                    "use ${env:VAR} and inject it from a secret store; rotate the exposed value",
                )
            )
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("paths", nargs="+", help="collector config files (.yaml/.yml/.json) or - for stdin")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--fail-on", default="medium", choices=SEVERITIES + ["none"], help="exit 1 at this level")
    p.add_argument("--min-severity", default="info", choices=SEVERITIES, help="hide findings below this level")
    p.add_argument("--ignore", action="append", default=[], help="check id or prefix to skip (repeatable)")
    args = p.parse_args(argv)
    results = []
    rank = SEVERITIES.index(args.min_severity)
    for path in args.paths:
        try:
            text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
            findings = lint(load_yaml_or_json(text))
        except (OSError, ValueError) as exc:
            print(f"error: {path}: {exc}", file=sys.stderr)
            return 2
        findings = [
            f
            for f in findings
            if SEVERITIES.index(f["severity"]) >= rank and not any(f["check"].startswith(i) for i in args.ignore)
        ]
        results.append({"file": path, "findings": findings})
    summary = {s: sum(1 for r in results for f in r["findings"] if f["severity"] == s) for s in SEVERITIES}
    if args.json:
        print(json.dumps({"files": results, "summary": summary}, indent=2))
    else:
        for r in results:
            for f in sorted(r["findings"], key=lambda x: -SEVERITIES.index(x["severity"])):
                print(f"{f['severity'].upper():6} {f['check']}: {r['file']}: {f['where']}: {f['message']}")
                if f["fix"]:
                    print(f"       -> {f['fix']}")
        print(f"\n{sum(summary.values())} finding(s): " + ", ".join(f"{summary[s]} {s}" for s in reversed(SEVERITIES)))
    if args.fail_on == "none":
        return 0
    return 1 if any(summary[s] for s in SEVERITIES[SEVERITIES.index(args.fail_on) :]) else 0


if __name__ == "__main__":
    sys.exit(main())
