# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILL_DIR = ROOT / "plugins" / "datamimic" / "skills" / "generate-test-data"
SOURCE = SKILL_DIR / "model-rules.json"
SKILL = SKILL_DIR / "SKILL.md"


def _rules() -> list[dict]:
    return json.loads(SOURCE.read_text(encoding="utf-8"))["rules"]


def test_rule_identifiers_are_unique_and_ordered() -> None:
    assert [rule["id"] for rule in _rules()] == ["R1", "R2", "R3", "R4"]


def test_every_rule_has_a_reason_and_two_examples() -> None:
    for rule in _rules():
        for field in ("rule", "reason", "positive", "negative"):
            assert rule[field].strip(), (rule["id"], field)


def test_generated_files_match_the_source() -> None:
    completed = subprocess.run(
        [sys.executable, str(ROOT / "script" / "render_model_rules.py"), "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_skill_summarises_every_rule_between_the_markers() -> None:
    text = SKILL.read_text(encoding="utf-8")
    start = text.index("<!-- BEGIN GENERATED: model-rules -->")
    end = text.index("<!-- END GENERATED: model-rules -->")
    block = text[start:end]
    for rule in _rules():
        assert f"**{rule['id']}**" in block


def test_the_contradicting_wordings_are_gone() -> None:
    # Negative control: the release notes and the plugin guide used to say that Python is only for algorithms.
    release = (ROOT / "docs" / "releases" / "5.0.md").read_text(encoding="utf-8")
    guide = (ROOT / "docs" / "agent_plugin.md").read_text(encoding="utf-8")
    assert "Typed Python functions are for algorithms" not in release
    assert "justified algorithmic role" not in guide
