import json
from types import SimpleNamespace

import pytest

from conftest import FIXTURES, checks, load_script, run_script

SKILL = "prometheus-alert-rules"
SCRIPT = "alert_rules_lint.py"
mod = load_script(SKILL, SCRIPT)
RULES = FIXTURES / "prometheus"
OPTS = SimpleNamespace(eval_interval=60.0, min_rate_window=60.0, severities=mod.KNOWN_SEVERITY_LABELS)


def lint_text(text: str):
    return mod.lint_doc(mod.load_yaml_or_json(text), OPTS)


def rule_doc(**rule) -> dict:
    return {"groups": [{"name": "g", "rules": [rule]}]}


GOOD_ALERT = {
    "alert": "HighErrors",
    "expr": "job:errors:ratio5m > 0.05",
    "for": "10m",
    "labels": {"severity": "critical"},
    "annotations": {"summary": "s", "description": "d", "runbook_url": "https://example.com/rb"},
}


def test_good_file_is_clean():
    assert lint_text((RULES / "rules-good.yml").read_text()) == []


def test_bad_file_findings():
    found = checks(lint_text((RULES / "rules-bad.yml").read_text()))
    expected = {
        "alert.value_in_labels",
        "alert.missing_for",
        "alert.missing_severity",
        "alert.unknown_severity",
        "alert.missing_runbook",
        "alert.missing_summary",
        "alert.high_cardinality_label",
        "alert.for_below_interval",
        "expr.short_rate_window",
        "expr.high_cardinality_by",
        "expr.no_threshold",
        "expr.rate_on_non_counter",
        "expr.irate_in_alert",
        "expr.unbalanced",
        "rule.invalid_name",
        "duration.invalid",
        "record.has_for",
        "record.naming",
        "group.duplicate_name",
        "group.empty",
    }
    assert expected <= found, expected - found


def test_runbook_severity_depends_on_alert_severity():
    crit = mod.lint_doc(rule_doc(**{**GOOD_ALERT, "annotations": {"summary": "s"}}), OPTS)
    warn = mod.lint_doc(
        rule_doc(**{**GOOD_ALERT, "labels": {"severity": "warning"}, "annotations": {"summary": "s"}}), OPTS
    )
    assert [f["severity"] for f in crit if f["check"] == "alert.missing_runbook"] == ["medium"]
    assert [f["severity"] for f in warn if f["check"] == "alert.missing_runbook"] == ["low"]


@pytest.mark.parametrize(
    "expr,expected",
    [
        ("up == 0", True),
        ("absent(up{job='x'})", True),
        ('rate(errors_total{code!="200"}[5m])', False),
        ("a and b", True),
        ('sum(x{l=~"a|>b"})', False),
    ],
)
def test_has_threshold(expr, expected):
    assert mod.has_threshold(expr) is expected


@pytest.mark.parametrize(
    "value,seconds",
    [("5m", 300), ("1h30m", 5400), ("0s", 0), ("1d", 86400), ("250ms", 0.25), ("5", None), (10, None), ("", None)],
)
def test_parse_duration(value, seconds):
    assert mod.parse_duration(value) == seconds


def test_watchdog_needs_no_for_or_threshold():
    rule = {**GOOD_ALERT, "alert": "Watchdog", "expr": "vector(1)"}
    rule.pop("for")
    assert mod.lint_doc(rule_doc(**rule), OPTS) == []


def test_duplicate_alert_and_both_alert_and_record():
    doc = {"groups": [{"name": "g", "rules": [GOOD_ALERT, GOOD_ALERT, {**GOOD_ALERT, "record": "a:b:c"}]}]}
    found = checks(mod.lint_doc(doc, OPTS))
    assert {"alert.duplicate", "rule.alert_and_record"} <= found
    same_name_other_labels = {**GOOD_ALERT, "labels": {"severity": "warning"}}
    doc = {"groups": [{"name": "g", "rules": [GOOD_ALERT, same_name_other_labels]}]}
    assert "alert.duplicate" not in checks(mod.lint_doc(doc, OPTS))


def test_group_interval_raises_for_threshold():
    doc = {"groups": [{"name": "g", "interval": "5m", "rules": [{**GOOD_ALERT, "for": "2m"}]}]}
    assert "alert.for_below_interval" in checks(mod.lint_doc(doc, OPTS))


def test_crd_and_api_formats():
    crd = lint_text((RULES / "prometheusrule-crd.yaml").read_text())
    assert checks(crd) == {"alert.missing_runbook", "alert.missing_description"}
    api = json.loads((RULES / "api-rules.json").read_text())
    found = checks(mod.lint_doc(api, OPTS))
    assert "alert.missing_for" in found and "record.naming" not in found


def test_not_a_rule_file():
    with pytest.raises(ValueError):
        mod.extract_groups({"scrape_configs": []})


def test_slo_generated_rules_are_clean():
    r = run_script(
        "slo-error-budget",
        "slo_calc.py",
        "alerts",
        "--name",
        "checkout",
        "--slo",
        "99.9",
        "--metric",
        "http_requests_total",
    )
    assert r.returncode == 0
    assert lint_text(r.stdout) == []


def test_cli(tmp_path):
    bad, good = str(RULES / "rules-bad.yml"), str(RULES / "rules-good.yml")
    assert run_script(SKILL, SCRIPT, good).returncode == 0
    assert run_script(SKILL, SCRIPT, bad).returncode == 1
    assert run_script(SKILL, SCRIPT, bad, "--fail-on", "none").returncode == 0
    r = run_script(SKILL, SCRIPT, bad, "--json", "--ignore", "alert.", "--min-severity", "medium")
    data = json.loads(r.stdout)
    seen = {f["check"] for f in data["files"][0]["findings"]}
    assert seen and not any(c.startswith("alert.") for c in seen)
    assert data["summary"]["low"] == 0
    r = run_script(SKILL, SCRIPT, str(RULES), "--json", no_pyyaml=True)
    assert r.returncode == 1 and len(json.loads(r.stdout)["files"]) == 4
    r = run_script(SKILL, SCRIPT, "-", stdin=(RULES / "rules-good.yml").read_text(), no_pyyaml=True)
    assert r.returncode == 0
    r = run_script(SKILL, SCRIPT, "--severities", "p1,p2", "-", stdin=json.dumps(rule_doc(**GOOD_ALERT)))
    assert "alert.unknown_severity" in r.stdout
    (tmp_path / "broken.yml").write_text("groups: [\n")
    assert run_script(SKILL, SCRIPT, str(tmp_path / "broken.yml"), no_pyyaml=True).returncode == 2
    assert run_script(SKILL, SCRIPT, str(tmp_path / "missing.yml")).returncode == 2
    assert run_script(SKILL, SCRIPT, "--help").returncode == 0
