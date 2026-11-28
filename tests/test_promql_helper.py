import json

import pytest

from conftest import FIXTURES, checks, load_script, run_script

SKILL = "promql-helper"
SCRIPT = "promql_check.py"
mod = load_script(SKILL, SCRIPT)


@pytest.mark.parametrize(
    "expr,expected",
    [
        ("histogram_quantile(0.99, sum by (job) (rate(x_bucket[5m])))", "histogram_quantile.missing_le"),
        ("histogram_quantile(0.99, sum(rate(x_bucket[5m])))", "histogram_quantile.missing_le"),
        ("histogram_quantile(0.99, sum without (le) (rate(x_bucket[5m])))", "histogram_quantile.missing_le"),
        ("histogram_quantile(99, sum by (le) (rate(x_bucket[5m])))", "histogram_quantile.quantile"),
        ("histogram_quantile(0.9, x_bucket)", "histogram_quantile.no_rate"),
        ("sum(rate(http_requests_total))", "rate.no_range"),
        ("rate(sum(http_requests_total)[5m:])", "rate.of_aggregation"),
        ("rate(http_requests_total[30s])", "rate.short_window"),
        ("rate(process_resident_memory_bytes[5m])", "rate.on_non_counter"),
        ("sum(http_requests_total)", "counter.raw"),
        ('sum(rate(x_total{job=~"api"}[5m]))', "regex.no_metachar"),
        ('sum(rate(x_total{path=~".*"}[5m]))', "regex.match_all"),
        ('count({__name__=~"node_.*"})', "selector.name_regex"),
        ("max_over_time(rate(x_total[5m])[7d:1m])", "subquery.expensive"),
        ("sum by (job) (rate(a_total[5m])) / sum by (job, code) (rate(b_total[5m]))", "binary.mismatched_grouping"),
        ("sum(rate(a_total[5m])) by (job) / sum(rate(b_total[5m]))", "binary.mismatched_grouping"),
        ("histogram_quantlie(0.9, sum by (le) (rate(x_bucket[5m])))", "function.unknown"),
        ("sum(rate(x_total[5m])", "expr.unbalanced"),
        ("", "expr.empty"),
    ],
)
def test_detects(expr, expected):
    assert expected in checks(mod.check_expr(expr))


@pytest.mark.parametrize(
    "expr",
    [
        "sum by (job) (rate(http_requests_total[5m]))",
        "histogram_quantile(0.99, sum by (le, job) (rate(http_request_duration_seconds_bucket[5m])))",
        "histogram_quantile(0.99, sum without (instance) (rate(x_bucket[5m])))",
        "sum by (job) (rate(a_total[5m])) / on (job) group_left sum by (job, code) (rate(b_total[5m]))",
        "sum by (job) (rate(errors_total[5m])) / sum by (job) (rate(requests_total[5m])) > 0.05",
        "sum(rate(x_total[$__rate_interval]))",
        'sum(rate(x_total{code=~"5.."}[5m]))',
        'label_replace(up, "svc", "$1", "job", "(.*)-prod")',
        "deriv(node_filesystem_avail_bytes[1h]) < 0",
        "increase(kube_pod_container_status_restarts_total[1h]) > 3",
        '1 - avg without (cpu, mode) (rate(node_cpu_seconds_total{mode="idle"}[5m]))',
        "predict_linear(node_filesystem_avail_bytes[6h], 4 * 3600) < 0",
        'absent(up{job="api"})',
        "# a comment\nup == 0",
    ],
)
def test_clean_expressions(expr):
    assert mod.check_expr(expr) == []


def test_grouping_parser():
    assert mod.aggregation_grouping("sum by (a, b) (x)") == ("by", frozenset({"a", "b"}))
    assert mod.aggregation_grouping("(sum(x) without (c))") == ("without", frozenset({"c"}))
    assert mod.aggregation_grouping("sum(x)") == ("none", frozenset())
    assert mod.aggregation_grouping("rate(x[5m])") is None


def test_min_rate_window_option():
    assert "rate.short_window" in checks(mod.check_expr("rate(x_total[2m])", min_rate_window=300))
    assert "rate.short_window" not in checks(mod.check_expr("rate(x_total[2m])"))


def test_extract_from_files():
    dash = json.loads((FIXTURES / "grafana" / "dashboard-good.json").read_text())
    found = mod.exprs_from_doc(dash, "d.json")
    assert len(found) == 2  # the Loki query is skipped
    rules = mod.load_yaml_or_json((FIXTURES / "prometheus" / "rules-good.yml").read_text())
    names = [label for label, _ in mod.exprs_from_doc(rules, "r.yml")]
    assert "r.yml: CheckoutHighErrorRate" in names and len(names) == 5
    api = json.loads((FIXTURES / "prometheus" / "api-rules.json").read_text())
    assert len(mod.exprs_from_doc(api, "api")) == 2
    blocks = mod.exprs_from_text((FIXTURES / "promql" / "queries.promql").read_text(), "q")
    assert len(blocks) == 10 and "\n" in blocks[5][1]


def test_cli():
    q = str(FIXTURES / "promql" / "queries.promql")
    r = run_script(SKILL, SCRIPT, q)
    assert r.returncode == 1 and "histogram_quantile.missing_le" in r.stdout
    r = run_script(SKILL, SCRIPT, q, "--json", "--min-severity", "high")
    data = json.loads(r.stdout)
    assert data["summary"]["medium"] == 0 and data["summary"]["high"] >= 1
    assert run_script(SKILL, SCRIPT, "-e", "sum(rate(x_total[5m]))").returncode == 0
    assert run_script(SKILL, SCRIPT, q, "--fail-on", "none").returncode == 0
    assert run_script(SKILL, SCRIPT, "--ignore", "histogram", q, "--fail-on", "high").returncode == 1
    r = run_script(SKILL, SCRIPT, str(FIXTURES / "prometheus"), no_pyyaml=True)
    assert r.returncode == 1 and "rules-bad.yml" in r.stdout
    assert run_script(SKILL, SCRIPT, "-", stdin="up == 0\n").returncode == 0
    assert run_script(SKILL, SCRIPT).returncode == 2
    assert run_script(SKILL, SCRIPT, "/nonexistent/file.promql").returncode == 2
    assert run_script(SKILL, SCRIPT, "--help").returncode == 0


def test_query_library_is_clean():
    import re

    from conftest import SKILLS

    text = (SKILLS / SKILL / "references" / "query-library.md").read_text()
    blocks = re.findall(r"```promql\n(.*?)```", text, re.S)
    assert len(blocks) >= 20
    for block in blocks:
        found = mod.check_expr(block)
        assert checks(found, "low") <= {"rate.on_non_counter"}, (block, found)
