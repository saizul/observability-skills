import copy
import json

import pytest

from conftest import FIXTURES, checks, load_script, run_script

SKILL = "otel-collector-review"
SCRIPT = "otelcol_lint.py"
mod = load_script(SKILL, SCRIPT)
GOOD = FIXTURES / "otel" / "collector-good.yaml"
BAD = FIXTURES / "otel" / "collector-bad.yaml"


def good() -> dict:
    return mod.load_yaml_or_json(GOOD.read_text())


def test_good_config_is_clean():
    assert mod.lint(good()) == []


def test_bad_config_findings():
    found = checks(mod.lint(mod.load_yaml_or_json(BAD.read_text())))
    expected = {
        "component.undefined",
        "component.unused",
        "connector.one_sided",
        "tls.skip_verify",
        "tls.disabled",
        "secret.hardcoded",
        "processor.memory_limiter_not_first",
        "processor.no_memory_limiter",
        "processor.batch_order",
        "processor.no_batch",
        "memory_limiter.no_check_interval",
        "exporter.logging_removed",
        "exporter.debug_detailed",
        "exporter.retry_on_failure_disabled",
        "receiver.binds_all_interfaces",
    }
    assert expected <= found, expected - found


def test_secret_value_never_printed():
    r = run_script(SKILL, SCRIPT, str(BAD), "--json")
    assert "NOT-A-REAL-KEY" not in r.stdout and "secret.hardcoded" in r.stdout
    r = run_script(SKILL, SCRIPT, str(BAD))
    assert "NOT-A-REAL-KEY" not in r.stdout


@pytest.mark.parametrize(
    "value,flagged",
    [("${env:API_KEY}", False), ("${API_KEY}", False), ("$API_KEY", False), ("${file:/run/key}", False), ("abc", True)],
)
def test_env_references_are_not_secrets(value, flagged):
    cfg = good()
    cfg["exporters"]["otlp/tempo"]["headers"] = {"x-api-key": value}
    assert ("secret.hardcoded" in checks(mod.lint(cfg))) is flagged


def test_missing_service_and_pipelines():
    assert checks(mod.lint({"receivers": {"otlp": None}})) == {"service.missing"}
    cfg = good()
    cfg["service"]["pipelines"] = {}
    assert "service.no_pipelines" in checks(mod.lint(cfg))
    with pytest.raises(ValueError):
        mod.lint(["not", "a", "map"])


def test_memory_limiter_limits_and_exporter_batching():
    cfg = good()
    cfg["processors"]["memory_limiter"] = {"check_interval": "1s"}
    assert "memory_limiter.no_limit" in checks(mod.lint(cfg))
    cfg = good()
    cfg["service"]["pipelines"]["metrics"]["processors"] = ["memory_limiter"]
    assert "processor.no_batch" in checks(mod.lint(cfg))
    cfg["exporters"]["prometheusremotewrite"]["sending_queue"] = {"batch": {"flush_timeout": "1s"}}
    assert "processor.no_batch" not in checks(mod.lint(cfg))


def test_tls_rules_for_local_and_cluster_endpoints():
    cfg = good()
    cfg["exporters"]["otlp/tempo"] = {"endpoint": "localhost:4317", "tls": {"insecure": True}}
    assert "tls.disabled" not in checks(mod.lint(cfg))
    cfg["exporters"]["otlp/tempo"] = {"endpoint": "tempo.monitoring.svc:4317", "tls": {"insecure": True}}
    fs = [f for f in mod.lint(cfg) if f["check"] == "tls.disabled"]
    assert fs and fs[0]["severity"] == "low"


def test_unused_and_disabled_extensions():
    cfg = copy.deepcopy(good())
    cfg["extensions"]["zpages"] = {}
    cfg["service"]["extensions"] = ["pprof"]
    found = checks(mod.lint(cfg))
    assert {"extension.not_enabled", "extension.no_health_check"} <= found


@pytest.mark.parametrize(
    "endpoint,host",
    [
        ("0.0.0.0:4317", "0.0.0.0"),
        ("https://a.example.com:443/v1", "a.example.com"),
        ("[::1]:4317", "::1"),
        (":4317", ""),
    ],
)
def test_endpoint_host(endpoint, host):
    assert mod.endpoint_host(endpoint) == host


def test_cli(tmp_path):
    assert run_script(SKILL, SCRIPT, str(GOOD), no_pyyaml=True).returncode == 0
    assert run_script(SKILL, SCRIPT, str(BAD), no_pyyaml=True).returncode == 1
    assert run_script(SKILL, SCRIPT, str(BAD), "--fail-on", "none").returncode == 0
    r = run_script(SKILL, SCRIPT, str(BAD), "--json", "--ignore", "secret", "--min-severity", "high")
    data = json.loads(r.stdout)
    seen = {f["check"] for f in data["files"][0]["findings"]}
    assert "secret.hardcoded" not in seen and data["summary"]["medium"] == 0
    r = run_script(SKILL, SCRIPT, "-", stdin=json.dumps(good()))
    assert r.returncode == 0
    (tmp_path / "bad.yaml").write_text("service:\n  pipelines: [\n")
    assert run_script(SKILL, SCRIPT, str(tmp_path / "bad.yaml"), no_pyyaml=True).returncode == 2
    assert run_script(SKILL, SCRIPT, str(tmp_path / "missing.yaml")).returncode == 2
    assert run_script(SKILL, SCRIPT, "--help").returncode == 0


def test_gateway_asset_is_clean():
    from conftest import SKILLS

    text = (SKILLS / SKILL / "assets" / "collector-gateway.yaml").read_text()
    assert mod.lint(mod.mini_yaml_load(text)) == []
    yaml = pytest.importorskip("yaml")
    assert yaml.safe_load(text) == mod.mini_yaml_load(text)
