#!/usr/bin/env python3
"""SLO and error budget calculator, with multi-window multi-burn-rate Prometheus rule generation.

Subcommands:
  budget   allowed downtime / failed requests for an SLO over a window
  status   SLI, budget consumed and burn rate from good/total counts (exit 1 when the budget is spent)
  alerts   Prometheus recording + alerting rules (SRE workbook multiwindow, multi-burn-rate) as YAML
  table    the "nines" table for common SLO targets

Pure arithmetic: offline, no Prometheus queries. Exit codes: 0 = ok, 1 = budget exhausted (status), 2 = bad input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

DURATION_RE = re.compile(r"^(?:(\d+)w)?(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$")
# SRE workbook (chapter 5) for a 30d window: share of budget burned in the long window -> severity.
BURN_POLICY = [
    # (budget fraction, long window, short window, severity)
    (0.02, "1h", "5m", "critical"),
    (0.05, "6h", "30m", "critical"),
    (0.10, "1d", "2h", "warning"),
    (0.10, "3d", "6h", "warning"),
]
COMMON_SLOS = [90.0, 95.0, 99.0, 99.5, 99.9, 99.95, 99.99, 99.999]


def parse_duration(text: str) -> int:
    m = DURATION_RE.match(text.strip())
    if not text.strip() or not m or not any(m.groups()):
        raise ValueError(f"invalid duration '{text}' (use e.g. 30d, 4w, 6h, 90m)")
    w, d, h, mi, s = (int(g or 0) for g in m.groups())
    return (((w * 7 + d) * 24 + h) * 60 + mi) * 60 + s


def parse_slo(value: str) -> float:
    """Accept 99.9, 99.9% or 0.999 and return the target as a fraction."""
    v = float(str(value).rstrip("%"))
    target = v / 100 if v > 1 else v
    if not 0 < target < 1:
        raise ValueError(f"SLO must be between 0 and 100% (exclusive), got {value}")
    return target


def human(seconds: float) -> str:
    seconds = round(seconds)
    parts = []
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seconds >= size:
            parts.append(f"{seconds // size}{unit}")
            seconds %= size
    return " ".join(parts) or "0s"


def budget(target: float, window_s: int, total: float | None = None) -> dict:
    allowed = 1 - target
    out = {
        "slo_percent": round(target * 100, 6),
        "window_seconds": window_s,
        "error_budget_fraction": allowed,
        "allowed_downtime_seconds": allowed * window_s,
        "allowed_downtime": human(allowed * window_s),
        "per_day": human(allowed * 86400),
        "per_week": human(allowed * 7 * 86400),
    }
    if total is not None:
        out["allowed_failed_requests"] = int(allowed * total)
    return out


def status(target: float, good: float, total: float, window_s: int, elapsed_s: int | None) -> dict:
    if total <= 0 or good < 0 or good > total:
        raise ValueError("need 0 <= good <= total and total > 0")
    bad = total - good
    sli = good / total
    allowed_fraction = 1 - target
    consumed = round(bad / (allowed_fraction * total), 9)
    out = {
        "sli_percent": round(sli * 100, 6),
        "slo_percent": round(target * 100, 6),
        "good": good,
        "bad": bad,
        "total": total,
        "allowed_bad": allowed_fraction * total,
        "budget_consumed_percent": round(consumed * 100, 2),
        "budget_remaining_percent": round((1 - consumed) * 100, 2) + 0.0,
        "met": consumed <= 1,
    }
    if elapsed_s:
        elapsed_s = min(elapsed_s, window_s)
        burn = consumed / (elapsed_s / window_s)
        out["elapsed_seconds"] = elapsed_s
        out["burn_rate"] = round(burn, 3)
        if burn > 0:
            remaining_s = max(0.0, (1 - consumed) / burn * window_s)
            out["budget_exhausted_in"] = human(remaining_s) if consumed < 1 else "now (budget spent)"
        out["projected_budget_consumed_percent"] = round(burn * 100, 2)
    return out


def burn_rates(window_s: int) -> list[dict]:
    rows = []
    for fraction, long_w, short_w, severity in BURN_POLICY:
        long_s = parse_duration(long_w)
        rate = fraction * window_s / long_s
        rows.append(
            {
                "budget_fraction": fraction,
                "long_window": long_w,
                "short_window": short_w,
                "burn_rate": round(rate, 2),
                "severity": severity,
                "time_to_exhaust": human(window_s / rate),
            }
        )
    return rows


def selector(*parts: str) -> str:
    inner = ",".join(p.strip().strip("{}") for p in parts if p and p.strip().strip("{}"))
    return "{" + inner + "}" if inner else ""


def error_ratio_expr(args, window: str) -> str:
    if args.sli == "latency":
        bucket = f"{args.metric}_bucket" if not args.metric.endswith("_bucket") else args.metric
        base = bucket[: -len("_bucket")]
        le = 'le="' + str(args.le) + '"'
        good = f"sum(rate({bucket}{selector(args.selector, le)}[{window}]))"
        total = f"sum(rate({base}_count{selector(args.selector)}[{window}]))"
        return f"1 - ({good} / {total})"
    errors = f"sum(rate({args.metric}{selector(args.selector, args.error_selector)}[{window}]))"
    total = f"sum(rate({args.metric}{selector(args.selector)}[{window}]))"
    return f"{errors} / {total}"


def yaml_str(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def alert_rules(args, target: float, window_s: int) -> str:
    name = args.name
    rows = burn_rates(window_s)
    windows = []
    for r in rows:
        for w in (r["short_window"], r["long_window"]):
            if w not in windows:
                windows.append(w)
    windows.sort(key=parse_duration)
    record = "slo:sli_error:ratio_rate"
    budget_s = f"{1 - target:.6g}"
    lines = [
        f"# Generated by slo_calc.py: SLO {target * 100:.6g}% over {args.window} for '{name}'",
        "# Multiwindow, multi-burn-rate alerts (Google SRE workbook, chapter 5).",
        "groups:",
        f"  - name: slo-{name}-recording",
        "    rules:",
    ]
    for w in windows:
        lines += [
            f"      - record: {record}{w}",
            f"        expr: {yaml_str(error_ratio_expr(args, w))}",
            "        labels:",
            f"          slo: {yaml_str(name)}",
        ]
    lines += [f"  - name: slo-{name}-alerts", "    rules:"]
    title = "".join(part.capitalize() for part in re.split(r"[^a-zA-Z0-9]+", name) if part)
    for r in rows:
        sel = f'{{slo="{name}"}}'
        expr = (
            f"({record}{r['long_window']}{sel} > ({r['burn_rate']} * {budget_s}))"
            f" and ({record}{r['short_window']}{sel} > ({r['burn_rate']} * {budget_s}))"
        )
        for_d = "2m" if r["severity"] == "critical" else "15m"
        summary = f"{name}: error budget burning {r['burn_rate']}x too fast"
        lines += [
            f"      - alert: {title}ErrorBudgetBurn",
            f"        expr: {yaml_str(expr)}",
            f"        for: {for_d}",
            "        labels:",
            f"          severity: {r['severity']}",
            f"          slo: {yaml_str(name)}",
            f"          long_window: {r['long_window']}",
            "        annotations:",
            f"          summary: {yaml_str(summary)}",
            "          description: "
            + yaml_str(
                f"At this rate {r['budget_fraction'] * 100:.0f}% of the {args.window} error budget is spent within "
                f"{r['long_window']}; the whole budget lasts {r['time_to_exhaust']}. "
                "Current error ratio: {{ $value | humanizePercentage }}."
            ),
            f"          runbook_url: {yaml_str(args.runbook_url)}",
        ]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawTextHelpFormatter)
    p.epilog = __doc__.split("\n\n", 1)[1]
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("budget", help="allowed downtime / failures")
    b.add_argument("--slo", required=True, help="target, e.g. 99.9 or 0.999")
    b.add_argument("--window", default="30d", help="SLO window (default 30d)")
    b.add_argument("--total", type=float, help="expected requests in the window, to get allowed failures")
    b.add_argument("--json", action="store_true")

    s = sub.add_parser("status", help="budget consumed from good/total counts")
    s.add_argument("--slo", required=True)
    s.add_argument("--good", type=float, required=True, help="good events so far in the window")
    s.add_argument("--total", type=float, required=True, help="all valid events so far in the window")
    s.add_argument("--window", default="30d")
    s.add_argument("--elapsed", help="time elapsed in the window, e.g. 12d (enables burn rate)")
    s.add_argument("--json", action="store_true")

    a = sub.add_parser("alerts", help="Prometheus burn-rate rules as YAML")
    a.add_argument("--name", required=True, help="SLO name, e.g. checkout-api")
    a.add_argument("--slo", required=True)
    a.add_argument("--window", default="30d")
    a.add_argument("--sli", choices=["availability", "latency"], default="availability")
    a.add_argument("--metric", required=True, help="counter (availability) or histogram (latency) name")
    a.add_argument("--selector", default="", help='label matchers for all events, e.g. job="checkout"')
    a.add_argument("--error-selector", default='code=~"5.."', help="matchers for bad events (availability)")
    a.add_argument("--le", default="0.3", help="latency threshold bucket in seconds (latency SLI)")
    a.add_argument("--runbook-url", default="https://example.com/runbooks/slo", help="runbook link for the alerts")
    a.add_argument("--json", action="store_true", help="print the burn-rate table as JSON instead of YAML")

    t = sub.add_parser("table", help="nines table")
    t.add_argument("--window", default="30d")
    t.add_argument("--json", action="store_true")

    args = p.parse_args(argv)
    try:
        window_s = parse_duration(args.window)
        if args.cmd == "budget":
            res = budget(parse_slo(args.slo), window_s, args.total)
            if args.json:
                print(json.dumps(res, indent=2))
            else:
                print(f"SLO {res['slo_percent']}% over {args.window}: error budget {res['error_budget_fraction']:.6g}")
                print(
                    f"  allowed downtime: {res['allowed_downtime']} "
                    f"(per day {res['per_day']}, per week {res['per_week']})"
                )
                if "allowed_failed_requests" in res:
                    print(f"  allowed failed requests: {res['allowed_failed_requests']} of {int(args.total)}")
            return 0
        if args.cmd == "status":
            elapsed = parse_duration(args.elapsed) if args.elapsed else None
            res = status(parse_slo(args.slo), args.good, args.total, window_s, elapsed)
            if args.json:
                print(json.dumps(res, indent=2))
            else:
                state = "MET" if res["met"] else "VIOLATED"
                print(f"SLI {res['sli_percent']}% vs SLO {res['slo_percent']}%: {state}")
                print(
                    f"  budget consumed {res['budget_consumed_percent']}% "
                    f"({int(res['bad'])} of {res['allowed_bad']:.0f} allowed bad events), "
                    f"remaining {res['budget_remaining_percent']}%"
                )
                if "burn_rate" in res:
                    print(
                        f"  burn rate {res['burn_rate']}x; projected end-of-window consumption "
                        f"{res['projected_budget_consumed_percent']}%; "
                        f"budget exhausted in {res.get('budget_exhausted_in', '-')}"
                    )
            return 1 if res["budget_consumed_percent"] >= 100 else 0
        if args.cmd == "alerts":
            target = parse_slo(args.slo)
            if args.json:
                print(json.dumps({"slo": args.name, "burn_rates": burn_rates(window_s)}, indent=2))
            else:
                print(alert_rules(args, target, window_s), end="")
            return 0
        rows = [budget(t / 100, window_s) for t in COMMON_SLOS]
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            print(f"{'SLO':>9}  {'downtime / ' + args.window:>18}  {'per day':>10}")
            for r in rows:
                print(f"{r['slo_percent']:>8}%  {r['allowed_downtime']:>18}  {r['per_day']:>10}")
        return 0
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
