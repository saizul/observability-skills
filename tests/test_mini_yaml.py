"""The YAML subset parser embedded in four scripts: copies stay identical and agree with PyYAML."""

import json
import re

import pytest

from conftest import FIXTURES, SKILLS, YAML_SCRIPTS, load_script

BLOCK_RE = re.compile(r"# --- BEGIN mini-yaml.*?# --- END mini-yaml ---", re.S)
mod = load_script("prometheus-alert-rules", "alert_rules_lint.py")


def test_all_copies_are_identical():
    blocks = []
    for skill, script in YAML_SCRIPTS:
        text = (SKILLS / skill / "scripts" / script).read_text()
        found = BLOCK_RE.findall(text)
        assert len(found) == 1, f"{script} must contain exactly one mini-yaml block"
        blocks.append(found[0])
    assert all(b == blocks[0] for b in blocks), "mini-yaml copies differ; copy the block from alert_rules_lint.py"


YAML_FIXTURES = sorted(p for p in FIXTURES.rglob("*") if p.suffix in (".yml", ".yaml"))


@pytest.mark.parametrize("path", YAML_FIXTURES, ids=lambda p: p.name)
def test_fixtures_match_pyyaml(path):
    yaml = pytest.importorskip("yaml")
    text = path.read_text()
    assert mod.mini_yaml_load(text) == yaml.safe_load(text)


def test_scalars_and_flow():
    doc = mod.mini_yaml_load(
        "a: 1\nb: 1.5\nc: true\nd: ~\ne: 'it''s'\nf: \"q\\\"x\"\ng: [1, two, {k: v}]\nh: {}\ni: 5m\nj: http://x:80/p#frag\n"
    )
    assert doc == {
        "a": 1,
        "b": 1.5,
        "c": True,
        "d": None,
        "e": "it's",
        "f": 'q"x',
        "g": [1, "two", {"k": "v"}],
        "h": {},
        "i": "5m",
        "j": "http://x:80/p#frag",
    }


def test_block_scalars_and_comments():
    doc = mod.mini_yaml_load("x: |\n  line1\n    indented\n  line3\ny: >-\n  folded\n  text\nz: v # comment\n")
    assert doc == {"x": "line1\n  indented\nline3\n", "y": "folded text", "z": "v"}


def test_sequences_of_maps_at_same_indent():
    doc = mod.mini_yaml_load("rules:\n- alert: A\n  expr: up == 0\n- alert: B\n  labels:\n    s: x\nnext: 1\n")
    assert doc == {"rules": [{"alert": "A", "expr": "up == 0"}, {"alert": "B", "labels": {"s": "x"}}], "next": 1}


def test_multiline_flow_and_document_marker():
    assert mod.mini_yaml_load("---\nk: [a,\n  b]\n") == {"k": ["a", "b"]}


@pytest.mark.parametrize(
    "text,message",
    [
        ("a: &x 1\nb: *x\n", "anchors"),
        ("a: 1\na: 2\n", "duplicate key"),
        ("a: 'open\n", "unterminated"),
        ("a: 1\n   b: 2\n", "scalar"),
        ("a:\n  b: 1\n c: 2\n", "indentation"),
    ],
)
def test_errors(text, message):
    with pytest.raises(mod.YamlError, match=message):
        mod.mini_yaml_load(text)


def test_loader_prefers_json_and_respects_env(monkeypatch):
    assert mod.load_yaml_or_json('{"groups": []}') == {"groups": []}
    monkeypatch.setenv("OBS_SKILLS_NO_PYYAML", "1")
    assert mod.load_yaml_or_json("groups: []\n") == {"groups": []}
    assert mod.load_yaml_or_json("") is None
    assert json.dumps(mod.load_yaml_or_json("a:\n  - 1\n")) == '{"a": [1]}'
