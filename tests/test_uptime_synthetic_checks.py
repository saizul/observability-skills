import json
from types import SimpleNamespace

import pytest

from conftest import FIXTURES, checks, load_script, run_script

SKILL = "uptime-synthetic-checks"
SCRIPT = "uptime_plan.py"
mod = load_script(SKILL, SCRIPT)
lint_rules = load_script("prometheus-alert-rules", "alert_rules_lint.py")
GOOD = FIXTURES / "uptime" / "plan-good.yaml"
BAD = FIXTURES / "uptime" / "plan-bad.yaml"
BASE = {
    "name": "home",
    "url": "https://www.example.com/",
    "regions": ["eu", "us"],
    "alert_after": 2,
    "keyword": "Welcome",
    "tls_expiry_days": 14,
    "owner": "web",
    "runbook": "https://example.com/rb",
}


def lint_one(**overrides):
    return checks(mod.lint({"checks": [{**BASE, **overrides}]}))


def test_good_plan_is_clean():
    assert mod.lint(mod.load_yaml_or_json(GOOD.read_text())) == []


def test_bad_plan_findings():
    found = checks(mod.lint(mod.load_yaml_or_json(BAD.read_text())))
    expected = {
        "check.timeout_ge_interval",
        "check.duplicate_name",
        "check.unknown_type",
        "check.single_region",
        "check.slow_detection",
        "check.side_effects",
        "check.internal_target",
        "check.alert_on_first_failure",
        "check.plain_http",
        "check.no_content_assertion",
        "check.no_tls_expiry",
        "check.no_owner",
        "check.no_runbook",
    }
    assert expected <= found, expected - found


def test_base_check_is_clean():
    assert lint_one() == set()


@pytest.mark.parametrize(
    "overrides,expected",
    [
        ({"timeout": "60s", "interval": "60s"}, "check.timeout_ge_interval"),
        ({"regions": "eu"}, "check.single_region"),
        ({"slo": 99.99, "interval": "5m", "alert_after": 3}, "check.slow_detection"),
        ({"interval": "10m", "tier": "critical"}, "check.slow_detection"),
        ({"url": "http://192.168.1.10/health"}, "check.internal_target"),
        ({"method": "post"}, "check.side_effects"),
        ({"interval": "1x"}, "duration.invalid"),
        ({"url": None}, "check.no_target"),
    ],
)
def test_individual_checks(overrides, expected):
    assert expected in lint_one(**overrides)


def test_private_regions_may_probe_internal_hosts():
    assert "check.internal_target" not in lint_one(url="https://10.1.2.3/", regions=["private-a", "private-b"])
    assert mod.is_internal("db.svc.cluster.local") and not mod.is_internal("example.com")


def test_side_effects_can_be_allowed_and_slo_ok():
    assert "check.side_effects" not in lint_one(method="POST", allow_side_effects=True)
    assert "check.slow_detection" not in lint_one(slo="99.9%", interval="30s", alert_after=2)


def test_blackbox_generation():
    parts = mod.blackbox(mod.load_yaml_or_json(GOOD.read_text()))
    modules = mod.mini_yaml_load(parts["modules"])["modules"]
    assert modules["homepage"]["http"]["fail_if_body_not_matches_regexp"] == ["Sign in"]
    assert modules["api_health"]["http"]["valid_status_codes"] == [200]
    assert modules["smtp"]["prober"] == "tcp"
    scrape = mod.mini_yaml_load(parts["scrape"])["scrape_configs"]
    assert scrape[0]["params"] == {"module": ["homepage"]}
    assert scrape[0]["relabel_configs"][2] == {"target_label": "__address__", "replacement": "blackbox-exporter:9115"}
    rules = mod.mini_yaml_load(parts["rules"])
    names = [r["alert"] for r in rules["groups"][0]["rules"]]
    assert names.count("EndpointDown") == 4 and names.count("TLSCertificateExpiringSoon") == 3
    opts = SimpleNamespace(eval_interval=60.0, min_rate_window=60.0, severities=lint_rules.KNOWN_SEVERITY_LABELS)
    assert lint_rules.lint_doc(rules, opts) == []


def test_generated_yaml_matches_pyyaml():
    yaml = pytest.importorskip("yaml")
    for text in mod.blackbox(mod.load_yaml_or_json(GOOD.read_text())).values():
        assert yaml.safe_load(text) == mod.mini_yaml_load(text)


def test_re2_escape():
    assert mod.re2_escape("a.b (c) $5 ok") == r"a\.b \(c\) \$5 ok"


def test_cli():
    assert run_script(SKILL, SCRIPT, "lint", str(GOOD)).returncode == 0
    assert run_script(SKILL, SCRIPT, "lint", str(BAD), no_pyyaml=True).returncode == 1
    assert run_script(SKILL, SCRIPT, "lint", str(BAD), "--fail-on", "none").returncode == 0
    data = json.loads(run_script(SKILL, SCRIPT, "lint", str(BAD), "--json").stdout)
    assert data["summary"]["high"] == 3
    r = run_script(SKILL, SCRIPT, "blackbox", str(GOOD), "--section", "rules")
    assert r.returncode == 0 and r.stdout.startswith("# ---- uptime-rules.yml") and "modules:" not in r.stdout
    r = run_script(SKILL, SCRIPT, "lint", "-", stdin=json.dumps({"checks": [BASE]}))
    assert r.returncode == 0
    assert run_script(SKILL, SCRIPT, "lint", "-", stdin="targets: []\n").returncode == 2
    assert run_script(SKILL, SCRIPT, "lint", "/nonexistent.yaml").returncode == 2
    assert run_script(SKILL, SCRIPT, "--help").returncode == 0


def test_example_plan_asset():
    from conftest import SKILLS

    text = (SKILLS / SKILL / "assets" / "uptime-plan.example.yaml").read_text()
    plan = mod.mini_yaml_load(text)
    assert mod.lint(plan) == []
    parts = mod.blackbox(plan)
    modules = mod.mini_yaml_load(parts["modules"])["modules"]
    assert modules["dns_www"]["dns"] == {"query_name": "www.example.com", "query_type": "A"}
    assert modules["http_redirect"]["http"]["follow_redirects"] is False
    assert modules["http_redirect"]["http"]["valid_status_codes"] == [301, 308]
