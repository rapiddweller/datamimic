# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""A starter project as plain files, ready to write into an empty directory."""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Literal

from pydantic import StrictStr

from datamimic_ce.authoring.domain.build_rules import catalog_diagnostic
from datamimic_ce.authoring.domain.common import AuthoringModel, validate_workspace_descriptor_path
from datamimic_ce.authoring.domain.diagnostics import AuthoringRuleId, Diagnostic, DiagnosticPhase
from datamimic_ce.authoring.domain.requests import PROJECT_ACCEPTANCE_PATH, PROJECT_ENTRY_PATH, BuildRequestV5


class ProjectPattern(StrEnum):
    """Starter projects that Build proves as written. CE ships one."""

    FLAT = "flat"


@dataclass(frozen=True, slots=True)
class ProjectScaffoldFile:
    path: PurePosixPath
    content: str

    def __post_init__(self) -> None:
        validate_workspace_descriptor_path(self.path)


@dataclass(frozen=True, slots=True)
class ProjectScaffold:
    pattern: ProjectPattern
    files: tuple[ProjectScaffoldFile, ...]

    @classmethod
    def from_starter(
        cls,
        pattern: ProjectPattern,
        entry_xml: str,
        acceptance: BuildRequestV5,
        project_files: tuple[ProjectScaffoldFile, ...] = (),
    ) -> ProjectScaffold:
        """Write the acceptance without its defaults, so that an agent edits only what matters."""
        unset = BuildRequestV5()
        payload: dict[str, object] = acceptance.taught_form("json")
        defaults: dict[str, object] = unset.taught_form("json")
        # The version stays first so the file always names the protocol it follows.
        kept = {
            "version": payload["version"],
            **{name: value for name, value in payload.items() if value != defaults.get(name)},
        }
        return ProjectScaffold(
            pattern=pattern,
            files=(
                ProjectScaffoldFile(PROJECT_ENTRY_PATH, f"{entry_xml}\n"),
                ProjectScaffoldFile(PROJECT_ACCEPTANCE_PATH, f"{json.dumps(kept, indent=2)}\n"),
                *project_files,
            ),
        )


class ProjectInitOutcome(StrEnum):
    WRITTEN = "written"
    NOT_WRITTEN = "not_written"


class ProjectInitResult(AuthoringModel):
    """Whether `init` completed; on failure, diagnostics name any files already written."""

    outcome: Literal[ProjectInitOutcome.WRITTEN, ProjectInitOutcome.NOT_WRITTEN]
    pattern: ProjectPattern | None = None
    files: tuple[StrictStr, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()

    @classmethod
    def written(cls, pattern: ProjectPattern, files: tuple[PurePosixPath, ...]) -> ProjectInitResult:
        return ProjectInitResult(
            outcome=ProjectInitOutcome.WRITTEN, pattern=pattern, files=tuple(str(path) for path in files)
        )

    @classmethod
    def from_input_error(cls, message: str) -> ProjectInitResult:
        diagnostic = catalog_diagnostic(AuthoringRuleId.INPUT, message, phase=DiagnosticPhase.MODEL)
        return ProjectInitResult(outcome=ProjectInitOutcome.NOT_WRITTEN, diagnostics=(diagnostic,))
