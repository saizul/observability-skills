#!/usr/bin/env python3
"""Audit Grafana dashboard JSON for portability, performance and readability problems.

Checks: hard-coded datasources, deprecated panel types (graph, singlestat, table-old, angular
plugins), panels without title or unit, duplicate panel ids, refresh faster than 30s, too many
panels, undefined and unused template variables, multi-value variables without a custom "All"
value, counters graphed without rate(), fixed rate() windows instead of $__rate_interval, old
schemaVersion, missing uid. Works on exported JSON, the /api/dashboards/uid/... response and
folders. Read-only and offline.

Exit codes: 0 = no findings at or above --fail-on, 1 = findings, 2 = unreadable input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SEVERITIES = ["info", "low", "medium", "high"]
DEPRECATED = {
    "graph": "timeseries",
    "singlestat": "stat",
    "table-old": "table",
    "grafana-piechart-panel": "piechart",
    "grafana-worldmap-panel": "geomap",
    "grafana-clock-panel": "a text or stat panel (angular plugin)",
    "flant-statusmap-panel": "state-timeline",
    "natel-discrete-panel": "state-timeline",
    "heatmap-old": "heatmap",
}
UNIT_PANELS = {"timeseries", "stat", "gauge", "bargauge", "graph", "singlestat"}
NO_QUERY_PANELS = {"row", "text", "news", "dashlist", "alertlist", "annolist", "welcome", "nodeGraph"}
SPECIAL_DS_UIDS = {"-- Grafana --", "-- Mixed --", "-- Dashboard --", "grafana"}
VAR_RE = re.compile(
    r"\$\{([a-zA-Z_][a-zA-Z0-9_]*)(?::[^}]*)?\}|\[\[([a-zA-Z_][a-zA-Z0-9_]*)\]\]|\$([a-zA-Z_][a-zA-Z0-9_]*)"
)
GLOBAL_VARS = {"timeFilter", "interval", "interval_ms", "range", "range_s", "range_ms", "rate_interval"}
REFRESH_RE = re.compile(r"^(\d+)(ms|s|m|h|d)$")


def finding(severity, check, where, message, fix=""):
    return {"severity": severity, "check": check, "where": where, "message": message, "fix": fix}


def refresh_seconds(value) -> float | None:
    m = REFRESH_RE.match(str(value or ""))
    if not m:
        return None
    return int(m.group(1)) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]


def unwrap(doc) -> dict:
    if isinstance(doc, dict) and isinstance(doc.get("dashboard"), dict):
        return doc["dashboard"]
    if isinstance(doc, dict) and ("panels" in doc or "rows" in doc):
        return doc
    raise ValueError("not a Grafana dashboard (expected 'panels', or 'dashboard' from the HTTP API)")


def all_panels(dash: dict) -> list[dict]:
    out = []
    for p in dash.get("panels") or []:
        if not isinstance(p, dict):
            continue
        out.append(p)
        out += [c for c in p.get("panels") or [] if isinstance(c, dict)]  # collapsed rows
    for row in dash.get("rows") or []:  # schema < 16
        out += [c for c in (row or {}).get("panels") or [] if isinstance(c, dict)]
    return out


def ds_ref(ds):
    """Return (kind, text): ('var', '$ds'), ('special', ...), ('hard', 'uid or name'), (None, None)."""
    if ds is None:
        return None, None
    if isinstance(ds, str):
        text = ds
    elif isinstance(ds, dict):
        text = ds.get("uid") or ""
        if not text:
            return None, None
    else:
        return None, None
    if "$" in text:
        return "var", text
    if text in SPECIAL_DS_UIDS or text.startswith("-- "):
        return "special", text
    return "hard", text


def strings_in(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from strings_in(v)
    elif isinstance(node, list):
        for v in node:
            yield from strings_in(v)


def used_vars(node) -> set[str]:
    names = set()
    for s in strings_in(node):
        for m in VAR_RE.finditer(s):
            names.add(m.group(1) or m.group(2) or m.group(3))
    return names


def rate_free(expr: str) -> str:
    reduced = re.sub(r'"(?:[^"\\]|\\.)*"', '""', expr)
    for _ in range(10):
        new = re.sub(r"\b(?:rate|irate|increase|resets|changes|absent)\s*\([^()]*\)", "0", reduced)
        if new == reduced:
            break
        reduced = new
    reduced = re.sub(r"\b(by|without|on|ignoring)\s*\([^()]*\)", "", reduced)
    return re.sub(r"\{[^{}]*\}", "", reduced)


def audit(dash: dict, source: str, opts) -> list[dict]:
    out = []
    title = dash.get("title") or ""
    where = f"{source} '{title}'"
    if not title:
        out.append(finding("medium", "dashboard.no_title", where, "dashboard has no title"))
    if not dash.get("uid"):
        out.append(
            finding(
                "low",
                "dashboard.no_uid",
                where,
                "no uid: links and provisioning break when it is re-imported",
                "set a stable uid (lowercase, max 40 chars)",
            )
        )
    schema = dash.get("schemaVersion")
    if isinstance(schema, int) and schema < 36:
        out.append(
            finding(
                "info",
                "dashboard.old_schema",
                where,
                f"schemaVersion {schema} (pre Grafana 9)",
                "open and save in current Grafana",
            )
        )
    secs = refresh_seconds(dash.get("refresh"))
    if secs is not None and secs < opts.min_refresh:
        out.append(
            finding(
                "medium",
                "dashboard.refresh_too_fast",
                where,
                f"auto-refresh every {dash.get('refresh')} runs every query for every viewer",
                f"use {int(opts.min_refresh)}s or more (and set min_refresh_interval on the server)",
            )
        )
    if not dash.get("tags"):
        out.append(finding("info", "dashboard.no_tags", where, "no tags", "tag by team/service for search"))

    panels = all_panels(dash)
    visible = [p for p in panels if p.get("type") != "row"]
    if len(visible) > opts.max_panels:
        out.append(
            finding(
                "low",
                "dashboard.too_many_panels",
                where,
                f"{len(visible)} panels (limit {opts.max_panels}): slow to load",
                "split by audience, or put detail in collapsed rows",
            )
        )

    templating = (dash.get("templating") or {}).get("list") or []
    defined = {v.get("name") for v in templating if isinstance(v, dict) and v.get("name")}
    defined |= {i.get("name") for i in dash.get("__inputs") or [] if isinstance(i, dict)}
    var_types = {v.get("name"): v.get("type") for v in templating if isinstance(v, dict)}
    ds_vars = {n for n, t in var_types.items() if t == "datasource"}

    ids = {}
    hard_ds = {}
    for p in panels:
        ptype = p.get("type", "")
        ptitle = p.get("title") or ""
        pwhere = f"{where} panel '{ptitle or p.get('id')}'"
        pid = p.get("id")
        if pid is not None:
            if pid in ids:
                out.append(finding("medium", "panel.duplicate_id", pwhere, f"panel id {pid} is used twice"))
            ids[pid] = True
        if ptype == "row":
            continue
        if not ptitle.strip() and ptype not in ("text",):
            out.append(finding("low", "panel.no_title", pwhere, f"{ptype or 'panel'} has no title"))
        if ptype in DEPRECATED:
            out.append(
                finding(
                    "medium",
                    "panel.deprecated_type",
                    pwhere,
                    f"'{ptype}' is deprecated (Angular panels are removed in Grafana 12)",
                    f"migrate to {DEPRECATED[ptype]}",
                )
            )
        if ptype in UNIT_PANELS:
            unit = ((p.get("fieldConfig") or {}).get("defaults") or {}).get("unit")
            legacy_unit = any(
                isinstance(y, dict) and y.get("format") not in (None, "short") for y in p.get("yaxes") or []
            )
            if not unit and not legacy_unit and not p.get("format"):
                out.append(
                    finding(
                        "low",
                        "panel.no_unit",
                        pwhere,
                        "no unit: numbers are shown without seconds/bytes/percent",
                        "set Standard options > Unit",
                    )
                )
        targets = [t for t in p.get("targets") or [] if isinstance(t, dict)]
        if not targets and ptype not in NO_QUERY_PANELS and not p.get("libraryPanel"):
            out.append(finding("low", "panel.no_queries", pwhere, "panel has no queries"))
        refs = [p.get("datasource")] + [t.get("datasource") for t in targets]
        for ref in refs:
            kind, text = ds_ref(ref)
            if kind == "hard":
                hard_ds.setdefault(text, []).append(ptitle or str(pid))
        for t in targets:
            expr = t.get("expr")
            if not isinstance(expr, str) or not expr.strip():
                continue
            ds = t.get("datasource") if isinstance(t.get("datasource"), dict) else p.get("datasource")
            if isinstance(ds, dict) and ds.get("type") not in (None, "prometheus"):
                continue
            if re.search(r"\|[=~]|\|\s*(json|logfmt)\b", expr):
                continue
            m = re.search(r"\b([a-zA-Z_:][a-zA-Z0-9_:]*_total)\b(?!\s*\()", rate_free(expr))
            if m:
                out.append(
                    finding(
                        "medium",
                        "query.counter_without_rate",
                        pwhere,
                        f"counter '{m.group(1)}' is graphed without rate()/increase()",
                        "wrap it: sum(rate(x_total[$__rate_interval]))",
                    )
                )
            fixed = re.findall(r"\b(?:rate|irate|increase)\s*\([^()\[]*\[(\d+[smhd])\]", expr)
            if fixed:
                out.append(
                    finding(
                        "low",
                        "query.fixed_rate_window",
                        pwhere,
                        f"rate() over a fixed [{fixed[0]}] window",
                        "use [$__rate_interval] so the window follows the scrape interval and zoom level",
                    )
                )

    for text, users in sorted(hard_ds.items()):
        fix = (
            f"use the ${next(iter(ds_vars))} variable" if ds_vars else "add a datasource variable and use ${datasource}"
        )
        out.append(
            finding(
                "medium",
                "datasource.hardcoded",
                where,
                f"datasource '{text}' hard-coded in {len(users)} panel/query reference(s) "
                f"({', '.join(sorted(set(users))[:5])})",
                fix + " so the dashboard works in other Grafana instances",
            )
        )

    body = {k: v for k, v in dash.items() if k not in ("templating", "__inputs", "__requires")}
    used = used_vars(body)
    for v in templating:
        if not isinstance(v, dict):
            continue
        used |= used_vars({k: val for k, val in v.items() if k not in ("name", "current", "options")})
    for name in sorted(used - defined - GLOBAL_VARS):
        if name.startswith("__") or name.isdigit():
            continue
        out.append(
            finding(
                "medium",
                "variable.undefined",
                where,
                f"${name} is used but not defined in templating",
                "define it or fix the name",
            )
        )
    for v in templating:
        if not isinstance(v, dict) or not v.get("name"):
            continue
        name, vtype = v["name"], v.get("type")
        if name not in used and vtype not in ("adhoc", "constant") and not opts.allow_unused_vars:
            out.append(finding("low", "variable.unused", where, f"variable ${name} is not used by any panel"))
        if vtype == "query" and v.get("includeAll") and not v.get("allValue"):
            out.append(
                finding(
                    "low",
                    "variable.all_without_custom_value",
                    where,
                    f"${name} has 'All' without a custom all value: the query gets a|b|c|... with every value",
                    'set Custom all value to ".*" (Prometheus) for shorter, faster queries',
                )
            )
        if vtype == "query" and v.get("refresh") == 2 and opts.flag_time_refresh:
            out.append(
                finding(
                    "info",
                    "variable.refresh_on_time_change",
                    where,
                    f"${name} re-queries on every time range change",
                    "use 'On dashboard load' unless values depend on time",
                )
            )
    return out


def iter_files(paths):
    for p in paths:
        if p == "-":
            yield "-", sys.stdin.read()
            continue
        path = Path(p)
        files = sorted(path.rglob("*.json")) if path.is_dir() else [path]
        for f in files:
            yield str(f), f.read_text(encoding="utf-8")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("paths", nargs="+", help="dashboard JSON files, directories, or - for stdin")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--fail-on", default="medium", choices=SEVERITIES + ["none"], help="exit 1 at this level")
    p.add_argument("--min-severity", default="info", choices=SEVERITIES, help="hide findings below this level")
    p.add_argument("--ignore", action="append", default=[], help="check id or prefix to skip (repeatable)")
    p.add_argument("--max-panels", type=int, default=30, help="panel count before too_many_panels (default 30)")
    p.add_argument("--min-refresh", default="30s", help="fastest acceptable auto-refresh (default 30s)")
    p.add_argument("--allow-unused-vars", action="store_true", help="do not report unused variables")
    p.add_argument("--flag-time-refresh", action="store_true", help="report variables refreshed on time change")
    args = p.parse_args(argv)
    args.min_refresh = refresh_seconds(args.min_refresh) or 30
    results = []
    rank = SEVERITIES.index(args.min_severity)
    try:
        for source, text in iter_files(args.paths):
            try:
                findings = audit(unwrap(json.loads(text)), source, args)
            except (json.JSONDecodeError, ValueError) as exc:
                if len(args.paths) == 1 and not Path(args.paths[0]).is_dir():
                    print(f"error: {source}: {exc}", file=sys.stderr)
                    return 2
                findings = [finding("high", "file.unreadable", source, str(exc))]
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
        print(f"\n{sum(summary.values())} finding(s): " + ", ".join(f"{summary[s]} {s}" for s in reversed(SEVERITIES)))
    if args.fail_on == "none":
        return 0
    return 1 if any(summary[s] for s in SEVERITIES[SEVERITIES.index(args.fail_on) :]) else 0


if __name__ == "__main__":
    sys.exit(main())
