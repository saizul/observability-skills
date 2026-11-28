import json
from datetime import timedelta, timezone

import pytest

from conftest import FIXTURES, load_script, run_script

SKILL = "incident-postmortem"
SCRIPT = "postmortem_timeline.py"
mod = load_script(SKILL, SCRIPT)
INC = FIXTURES / "incident"


def analyse(name, date=None, tz=timezone.utc):
    meta, events, problems = mod.parse_events((INC / name).read_text(), tz, date)
    events, marks, metrics, more = mod.analyse(events)
    return meta, events, marks, metrics, problems + more


def test_text_timeline_metrics():
    _, events, marks, metrics, problems = analyse("timeline.txt")
    assert len(events) == 6
    assert metrics == {
        "time_to_detect": 360,
        "time_to_acknowledge": 180,
        "time_to_mitigate": 1680,
        "time_to_resolve": 4020,
        "customer_impact": 1680,
    }
    assert problems == []
    assert events[3]["tag"] is None and "status page" in events[3]["event"]


def test_csv_with_offsets_sorted():
    _, events, marks, metrics, problems = analyse("timeline.csv")
    assert events[0]["event"] == "Bad config pushed"
    assert marks["start"].utcoffset() == timedelta(hours=6)
    assert metrics["time_to_detect"] == 360
    names = {p["check"] for p in problems}
    assert "events.unsorted" in names and "milestone.missing_acknowledged" in names


def test_json_aliases_and_gap():
    meta, _, marks, metrics, problems = analyse("timeline.json")
    assert meta["severity"] == "SEV2"
    assert set(marks) == set(mod.MILESTONES)
    assert metrics["time_to_detect"] == 25 * 60
    assert any(p["check"] == "timeline.gap" for p in problems)


def test_bad_timeline_problems():
    _, _, _, _, problems = analyse("timeline-bad.txt", date="2026-11-20")
    names = {p["check"] for p in problems}
    assert {"milestone.order", "milestone.missing_start", "milestone.missing_resolved", "line.no_time"} <= names
    assert "time.no_timezone" in names


def test_time_without_date_needs_date():
    _, events, problems = mod.parse_events("14:05 [start] x\n", timezone.utc, None)
    assert events == [] and problems[0]["check"] == "time.invalid"


@pytest.mark.parametrize(
    "tag,canonical", [("ACK", "acknowledged"), ("impact", "start"), ("fixed", "resolved"), ("deploy", "deploy")]
)
def test_aliases(tag, canonical):
    assert mod.tag_of(tag) == canonical


@pytest.mark.parametrize(
    "seconds,text", [(360, "6m"), (4020, "1h 07m"), (75, "1m 15s"), (None, "unknown"), (-60, "-1m")]
)
def test_fmt_span(seconds, text):
    assert mod.fmt_span(seconds) == text


def test_cli():
    r = run_script(SKILL, SCRIPT, str(INC / "timeline.txt"))
    assert r.returncode == 0 and "| Time to detect (start -> detected) | 6m |" in r.stdout
    r = run_script(
        SKILL, SCRIPT, str(INC / "timeline.txt"), "--template", "--title", "Checkout down", "--severity", "SEV1"
    )
    assert r.returncode == 0
    assert r.stdout.startswith("# Postmortem: Checkout down") and "| Severity | SEV1 |" in r.stdout
    assert "## Action items" in r.stdout and "blameless" in r.stdout
    r = run_script(SKILL, SCRIPT, str(INC / "timeline.json"), "--json")
    data = json.loads(r.stdout)
    assert data["metrics_seconds"]["time_to_resolve"] == 7200 and data["incident"]["owner"] == "search team"
    r = run_script(SKILL, SCRIPT, str(INC / "timeline-bad.txt"), "--date", "2026-11-20", "--tz", "+06:00")
    assert r.returncode == 1 and "milestone.order" in r.stderr and "+0600" in r.stdout
    r = run_script(
        SKILL, SCRIPT, "-", "--date", "2026-11-20", stdin="09:00 [start] a\n09:05 [detected] b\n09:30 [resolved] c\n"
    )
    assert r.returncode == 0
    assert run_script(SKILL, SCRIPT, "-", stdin="nothing here\n").returncode == 2
    assert run_script(SKILL, SCRIPT, str(INC / "missing.txt")).returncode == 2
    assert run_script(SKILL, SCRIPT, "--help").returncode == 0
