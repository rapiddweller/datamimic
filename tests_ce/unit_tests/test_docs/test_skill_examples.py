# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import shutil
from pathlib import Path

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.domain.requests import PROJECT_ENTRY_PATH, ReadyBuild
from datamimic_ce.interfaces.mcp.server import SERVER_INSTRUCTIONS

ROOT = Path(__file__).resolve().parents[3]
SKILL_DIR = ROOT / "plugins" / "datamimic" / "skills" / "generate-test-data"
EXAMPLES = SKILL_DIR / "examples"


@pytest.mark.parametrize("name", ["bank-accounts", "orders-json", "order-lifecycle", "insurance-claims"])
def test_skill_example_builds_ready(tmp_path: Path, name: str) -> None:
    # The patterns reference points agents at these projects; they must stay provable.
    project = tmp_path / name
    shutil.copytree(EXAMPLES / name, project)
    built = create_authoring_application(project, descriptor_path=PROJECT_ENTRY_PATH).build()
    assert isinstance(built, ReadyBuild), built.model_dump_json()[:2000]


def test_every_example_is_named_in_the_patterns_reference() -> None:
    patterns = (SKILL_DIR / "references" / "patterns.md").read_text(encoding="utf-8")
    for example in sorted(p.name for p in EXAMPLES.iterdir() if p.is_dir()):
        assert f"examples/{example}/" in patterns


def test_skill_repeats_the_server_instructions_verbatim() -> None:
    # A client without the plugin gets the same workflow sentence from the server.
    assert SERVER_INSTRUCTIONS in (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
