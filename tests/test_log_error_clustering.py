import gzip
import json

import pytest

from conftest import FIXTURES, load_script, run_script

SKILL = "log-error-clustering"
SCRIPT = "log_cluster.py"
mod = load_script(SKILL, SCRIPT)
LOGS = FIXTURES / "logs"


def clusters_for(*names, level="error", include_unleveled=False):
    events = []
    for n in names:
        with open(LOGS / n) as fh:
            events += list(mod.read_events(fh, n))
    return mod.cluster(events, level, include_unleveled)


@pytest.mark.parametrize(
    "message,template",
    [
        ("payment failed for order 1042: card declined", "payment failed for order <num>: card declined"),
        ("upstream 10.0.3.17:8443 timed out after 30s", "upstream <ip> timed out after <num>"),
        ("job 7f9c2a1e-4b3d-4c8e-9a1f-2b6d8e0c1a55 failed", "job <uuid> failed"),
        ("user 'bob' not found", 'user "<str>" not found'),
        ("GET https://api.example.com/x?id=5&sig=abc failed", "GET https://api.example.com/x?<query> failed"),
        ("ptr 0xdeadbeef, hash 9f86d081884c7d65", "ptr <hex>, hash <hex>"),
        ("at 2026-11-20T14:03:02Z mail to a.b@example.com", "at <ts> mail to <email>"),
        ("batch 1, 2, 3, 4, 5 failed", "batch <num>... failed"),
    ],
)
def test_template(message, template):
    assert mod.template(message) == template


def test_redaction():
    token = "abcd" + "1234efgh5678"
    text = f"login failed token={token} Authorization: Bearer {token}xyz password=hunter22 for a@example.com"
    out = mod.redact(text)
    assert token not in out and "hunter22" not in out and "a@example.com" not in out
    assert "token=<redacted>" in out and "Bearer <redacted>" in out


@pytest.mark.parametrize(
    "line,level,message",
    [
        ('{"level":"error","msg":"boom","time":"2026-01-01T00:00:00Z"}', "error", "boom"),
        ('{"severity":"WARNING","message":"slow"}', "warn", "slow"),
        ('{"level":50,"msg":"pino error"}', "error", "pino error"),
        ('{"log":{"level":"error"},"error":{"message":"nested"}}', "error", "nested"),
        ('time=2026-01-01T00:00:00Z level=error msg="auth failed" client=1.2.3.4', "error", "auth failed"),
        ("2026-11-20 14:10:05,456 ERROR Failed to process job 8812", "error", "Failed to process job 8812"),
        ("[2026-11-20 14:10:05] [warn] disk almost full", "warn", "disk almost full"),
        ("E1120 14:10:05 something", None, "E1120 14:10:05 something"),
        ("request failed with ERROR in the middle", "error", "request failed with ERROR in the middle"),
    ],
)
def test_parse_line(line, level, message):
    ev = mod.parse_line(line)
    assert ev["level"] == level
    assert ev["message"].split("\n")[0] == message


def test_jsonl_clusters():
    clusters, matched, total = clusters_for("app.jsonl")
    assert total == 9 and matched == 7
    top = clusters[0]
    assert top["count"] == 3 and top["template"] == "payment failed for order <num>: card declined"
    assert top["first_seen"] == "2026-11-20T14:03:02Z" and top["last_seen"] == "2026-11-20T14:04:11Z"
    login = next(c for c in clusters if c["template"].startswith("login failed"))
    assert login["first_seen"] == "2026-11-20T14:06:40Z"
    assert "fake-test-value" not in json.dumps(clusters)


def test_stack_traces_join_and_exception_type():
    clusters, matched, _ = clusters_for("worker.log")
    job = next(c for c in clusters if c["template"].startswith("Failed to process job"))
    assert job["count"] == 2 and job["exception"] == "ValueError"
    assert "Traceback" in job["sample"]
    assert any(c["level"] == "fatal" for c in clusters)
    warn_clusters, _, _ = clusters_for("worker.log", level="warn")
    assert len(warn_clusters) == len(clusters) + 1


def test_logfmt_and_unleveled():
    clusters, _, _ = clusters_for("gateway-logfmt.log")
    assert [c["count"] for c in clusters] == [2, 1]
    assert "Bearer" not in json.dumps(clusters)
    with_unleveled, matched, _ = clusters_for("app.jsonl", level="fatal", include_unleveled=False)
    assert matched == 0 and with_unleveled == []


def test_gzip_and_cli_baseline(tmp_path):
    gz = tmp_path / "old.log.gz"
    with gzip.open(gz, "wt") as fh:
        fh.write((LOGS / "app.jsonl").read_text())
    base = run_script(SKILL, SCRIPT, str(gz), "--json")
    assert base.returncode == 0
    baseline = tmp_path / "baseline.json"
    baseline.write_text(base.stdout)
    same = run_script(SKILL, SCRIPT, str(LOGS / "app.jsonl"), "--baseline", str(baseline))
    assert same.returncode == 0 and "0 new cluster(s)" in same.stdout
    new = run_script(SKILL, SCRIPT, str(LOGS), "--baseline", str(baseline), "--json")
    data = json.loads(new.stdout)
    assert new.returncode == 1 and data["new_cluster_count"] >= 3
    assert all(
        c["new"] is (c["id"] not in {x["id"] for x in json.loads(base.stdout)["clusters"]}) for c in data["clusters"]
    )


def test_cli():
    r = run_script(SKILL, SCRIPT, str(LOGS), "--top", "2")
    assert r.returncode == 0 and "more (use --top or --json)" in r.stdout
    assert run_script(SKILL, SCRIPT, str(LOGS), "--max-events", "3").returncode == 1
    assert run_script(SKILL, SCRIPT, str(LOGS), "--max-events", "1000").returncode == 0
    r = run_script(SKILL, SCRIPT, "-", "--json", stdin='{"level":"error","msg":"x 1"}\n{"level":"error","msg":"x 2"}\n')
    assert json.loads(r.stdout)["clusters"][0]["count"] == 2
    assert run_script(SKILL, SCRIPT, "/nonexistent.log").returncode == 2
    assert run_script(SKILL, SCRIPT, "--help").returncode == 0
