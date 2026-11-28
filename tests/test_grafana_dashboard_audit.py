import copy
import json
from types import SimpleNamespace

import pytest

from conftest import FIXTURES, checks, load_script, run_script

SKILL = "grafana-dashboard-audit"
SCRIPT = "dashboard_audit.py"
mod = load_script(SKILL, SCRIPT)
GOOD = FIXTURES / "grafana" / "dashboard-good.json"
BAD = FIXTURES / "grafana" / "dashboard-bad.json"
OPTS = SimpleNamespace(max_panels=30, min_refresh=30, allow_unused_vars=False, flag_time_refresh=False)


def audit(dash, **opts):
    return mod.audit(mod.unwrap(dash), "test.json", SimpleNamespace(**{**vars(OPTS), **opts}))


def good() -> dict:
    return json.loads(GOOD.read_text())


def test_good_dashboard_is_clean():
    assert audit(good()) == []


def test_bad_dashboard_findings():
    found = checks(audit(json.loads(BAD.read_text())))
    expected = {
        "dashboard.refresh_too_fast",
        "dashboard.no_uid",
        "dashboard.old_schema",
        "dashboard.no_tags",
        "panel.deprecated_type",
        "panel.duplicate_id",
        "panel.no_title",
        "panel.no_unit",
        "panel.no_queries",
        "datasource.hardcoded",
        "query.counter_without_rate",
        "query.fixed_rate_window",
        "variable.undefined",
        "variable.unused",
        "variable.all_without_custom_value",
    }
    assert expected <= found, expected - found


def test_collapsed_row_panels_are_checked():
    fs = audit(json.loads(BAD.read_text()))
    assert any(f["check"] == "panel.deprecated_type" and "Codes" in f["where"] for f in fs)


def test_hardcoded_datasource_grouped_and_uses_existing_variable():
    d = good()
    d["panels"][1]["datasource"] = {"type": "prometheus", "uid": "abc123"}
    d["panels"][2]["datasource"] = {"type": "prometheus", "uid": "abc123"}
    fs = [f for f in audit(d) if f["check"] == "datasource.hardcoded"]
    assert len(fs) == 1 and "2 panel" in fs[0]["message"] and "$datasource" in fs[0]["fix"]


def test_inputs_from_export_count_as_defined():
    d = good()
    d["__inputs"] = [{"name": "DS_PROM", "type": "datasource"}]
    d["panels"][1]["datasource"] = {"type": "prometheus", "uid": "${DS_PROM}"}
    assert "variable.undefined" not in checks(audit(d))


@pytest.mark.parametrize("refresh,flagged", [("5s", True), ("10s", True), ("30s", False), ("1m", False), ("", False)])
def test_refresh(refresh, flagged):
    d = good()
    d["refresh"] = refresh
    assert ("dashboard.refresh_too_fast" in checks(audit(d))) is flagged


def test_too_many_panels_and_options():
    d = good()
    extra = copy.deepcopy(d["panels"][1])
    d["panels"] += [{**copy.deepcopy(extra), "id": 100 + i} for i in range(5)]
    assert "dashboard.too_many_panels" in checks(audit(d, max_panels=4))
    d = good()
    d["templating"]["list"].append({"name": "env", "type": "custom", "query": "a,b"})
    assert "variable.unused" in checks(audit(d))
    assert "variable.unused" not in checks(audit(d, allow_unused_vars=True))
    d["templating"]["list"][1]["refresh"] = 2
    assert "variable.refresh_on_time_change" in checks(audit(d, flag_time_refresh=True))


def test_builtin_variables_are_not_undefined():
    d = good()
    d["panels"][1]["targets"][0]["expr"] = "sum(increase(x_total[$__range])) / $__range_s + $__interval_ms"
    assert "variable.undefined" not in checks(audit(d))


def test_legacy_rows_schema_and_not_a_dashboard():
    legacy = {"title": "old", "uid": "x", "rows": [{"panels": [{"id": 1, "type": "singlestat", "title": "t"}]}]}
    assert "panel.deprecated_type" in checks(audit(legacy))
    with pytest.raises(ValueError):
        mod.unwrap({"hello": "world"})


def test_cli(tmp_path):
    assert run_script(SKILL, SCRIPT, str(GOOD)).returncode == 0
    assert run_script(SKILL, SCRIPT, str(BAD)).returncode == 1
    assert run_script(SKILL, SCRIPT, str(BAD), "--fail-on", "high").returncode == 0
    r = run_script(SKILL, SCRIPT, str(FIXTURES / "grafana"), "--json", "--ignore", "panel", "--min-severity", "low")
    data = json.loads(r.stdout)
    assert len(data["files"]) == 2
    seen = {f["check"] for fr in data["files"] for f in fr["findings"]}
    assert not any(c.startswith("panel.") for c in seen) and data["summary"]["info"] == 0
    assert run_script(SKILL, SCRIPT, "-", stdin=GOOD.read_text()).returncode == 0
    (tmp_path / "x.json").write_text("{not json")
    assert run_script(SKILL, SCRIPT, str(tmp_path / "x.json")).returncode == 2
    assert run_script(SKILL, SCRIPT, str(tmp_path / "nope.json")).returncode == 2
    assert run_script(SKILL, SCRIPT, "--help").returncode == 0
