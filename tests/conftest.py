"""Shared helpers: import skill scripts by path, run them, and locate fixtures."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "skills"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
YAML_SCRIPTS = [
    ("prometheus-alert-rules", "alert_rules_lint.py"),
    ("promql-helper", "promql_check.py"),
    ("uptime-synthetic-checks", "uptime_plan.py"),
    ("otel-collector-review", "otelcol_lint.py"),
]


def load_script(skill: str, filename: str):
    path = SKILLS / skill / "scripts" / filename
    name = f"skill_{skill.replace('-', '_')}_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def run_script(skill: str, filename: str, *args: str, stdin: str | None = None, no_pyyaml: bool = False):
    path = SKILLS / skill / "scripts" / filename
    env = dict(os.environ)
    if no_pyyaml:
        env["OBS_SKILLS_NO_PYYAML"] = "1"
    return subprocess.run(
        [sys.executable, str(path), *args],
        capture_output=True,
        text=True,
        input=stdin,
        timeout=60,
        check=False,
        env=env,
    )


def checks(findings, min_sev: str = "info") -> set[str]:
    order = ["info", "low", "medium", "high"]
    return {f["check"] for f in findings if order.index(f["severity"]) >= order.index(min_sev)}
