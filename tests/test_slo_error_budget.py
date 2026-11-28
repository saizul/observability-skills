import json

import pytest

from conftest import load_script, run_script

SKILL = "slo-error-budget"
SCRIPT = "slo_calc.py"
mod = load_script(SKILL, SCRIPT)
lint = load_script("prometheus-alert-rules", "alert_rules_lint.py")


@pytest.mark.parametrize("value,target", [("99.9", 0.999), ("99.9%", 0.999), ("0.995", 0.995), ("95", 0.95)])
def test_parse_slo(value, target):
    assert mod.parse_slo(value) == pytest.approx(target)


@pytest.mark.parametrize("value", ["100", "0", "-5", "150"])
def test_parse_slo_rejects(value):
    with pytest.raises(ValueError):
        mod.parse_slo(value)


def test_durations():
    assert mod.parse_duration("30d") == 30 * 86400
    assert mod.parse_duration("4w") == 28 * 86400
    assert mod.parse_duration("1h30m") == 5400
    with pytest.raises(ValueError):
        mod.parse_duration("month")
    assert mod.human(43.2 * 60) == "43m 12s"
    assert mod.human(0) == "0s"


def test_budget_numbers():
    b = mod.budget(0.999, 30 * 86400, total=10_000_000)
    assert b["allowed_downtime_seconds"] == pytest.approx(2592)
    assert b["allowed_downtime"] == "43m 12s"
    assert b["allowed_failed_requests"] == 10_000
    assert mod.budget(0.9999, 30 * 86400)["allowed_downtime"] == "4m 19s"


def test_status_and_burn_rate():
    s = mod.status(0.999, good=999_600, total=1_000_000, window_s=30 * 86400, elapsed_s=10 * 86400)
    assert s["budget_consumed_percent"] == pytest.approx(40.0)
    assert s["burn_rate"] == pytest.approx(1.2)
    assert s["met"] is True
    assert s["budget_exhausted_in"] == "15d"
    exact = mod.status(0.999, good=999_000, total=1_000_000, window_s=30 * 86400, elapsed_s=None)
    assert exact["met"] is True and exact["budget_consumed_percent"] == pytest.approx(100.0)
    over = mod.status(0.999, good=998_000, total=1_000_000, window_s=30 * 86400, elapsed_s=None)
    assert over["met"] is False and over["budget_remaining_percent"] == pytest.approx(-100.0)
    with pytest.raises(ValueError):
        mod.status(0.999, good=5, total=4, window_s=86400, elapsed_s=None)


def test_burn_rates_match_sre_workbook():
    rows = mod.burn_rates(30 * 86400)
    assert [r["burn_rate"] for r in rows] == [14.4, 6.0, 3.0, 1.0]
    assert [r["severity"] for r in rows] == ["critical", "critical", "warning", "warning"]
    assert mod.burn_rates(28 * 86400)[0]["burn_rate"] == pytest.approx(13.44)


def generate(*extra):
    r = run_script(SKILL, SCRIPT, "alerts", "--name", "checkout-api", "--slo", "99.9", *extra)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_alert_rules_availability():
    text = generate("--metric", "http_requests_total", "--selector", 'job="checkout"')
    doc = lint.mini_yaml_load(text)
    recording, alerts = doc["groups"]
    records = [r["record"] for r in recording["rules"]]
    assert records == [f"slo:sli_error:ratio_rate{w}" for w in ("5m", "30m", "1h", "2h", "6h", "1d", "3d")]
    assert 'job="checkout",code=~"5.."' in recording["rules"][0]["expr"]
    assert len(alerts["rules"]) == 4
    first = alerts["rules"][0]
    assert first["alert"] == "CheckoutApiErrorBudgetBurn"
    assert "ratio_rate1h" in first["expr"] and "ratio_rate5m" in first["expr"] and "14.4 * 0.001" in first["expr"]
    assert lint.lint_doc(doc, lint_opts()) == []


def test_alert_rules_latency():
    text = generate("--sli", "latency", "--metric", "http_request_duration_seconds", "--le", "0.5")
    doc = lint.mini_yaml_load(text)
    expr = doc["groups"][0]["rules"][0]["expr"]
    assert 'http_request_duration_seconds_bucket{le="0.5"}' in expr
    assert "http_request_duration_seconds_count[5m]" in expr and expr.startswith("1 - (")
    assert lint.lint_doc(doc, lint_opts()) == []


def lint_opts():
    from types import SimpleNamespace

    return SimpleNamespace(eval_interval=60.0, min_rate_window=60.0, severities=lint.KNOWN_SEVERITY_LABELS)


def test_cli():
    r = run_script(SKILL, SCRIPT, "budget", "--slo", "99.95", "--window", "4w", "--json")
    assert json.loads(r.stdout)["allowed_downtime"] == "20m 10s"
    r = run_script(SKILL, SCRIPT, "status", "--slo", "99.9", "--good", "998000", "--total", "1000000")
    assert r.returncode == 1 and "VIOLATED" in r.stdout
    r = run_script(
        SKILL, SCRIPT, "status", "--slo", "99.9", "--good", "999900", "--total", "1000000", "--elapsed", "3d"
    )
    assert r.returncode == 0 and "burn rate" in r.stdout
    r = run_script(SKILL, SCRIPT, "table", "--json")
    assert len(json.loads(r.stdout)) == 8
    r = run_script(SKILL, SCRIPT, "alerts", "--name", "x", "--slo", "99", "--metric", "m_total", "--json")
    assert json.loads(r.stdout)["burn_rates"][0]["burn_rate"] == 14.4
    assert run_script(SKILL, SCRIPT, "budget", "--slo", "100").returncode == 2
    assert run_script(SKILL, SCRIPT, "budget", "--slo", "99", "--window", "1month").returncode == 2
    assert run_script(SKILL, SCRIPT, "--help").returncode == 0
