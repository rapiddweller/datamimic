# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Named boundaries from Authoring application to CE-owned adapters."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PurePosixPath
from typing import Literal, Protocol

from .domain.capabilities import DslCatalogSnapshot
from .domain.diagnostics import Diagnostic
from .domain.dm_json import DmJsonCompilation, DmJsonDocumentV1
from .domain.project_run import ExternalEffect, ProjectParam, ProjectRunExecution
from .domain.reference import ReferenceLookupResult
from .domain.requests import (
    BoundedExecutionEvidence,
    BoundedExecutionRequest,
    BuildArtifact,
    BuildOutcome,
    IncludeGraphResult,
    LintResult,
    ReferenceRequest,
)


class DmJsonDescriptorContract(Protocol):
    def compile(self, document: DmJsonDocumentV1) -> DmJsonCompilation: ...
    def decompile(self, xml: str) -> DmJsonDocumentV1: ...
    def document_schema(self) -> dict[str, object]: ...
    def project_document_schema(self, schema: Mapping[str, object]) -> dict[str, object]: ...


class DslCatalog(Protocol):
    def exporter_names(self) -> frozenset[str]: ...
    def snapshot(self) -> DslCatalogSnapshot: ...
    def reference(self, request: ReferenceRequest) -> ReferenceLookupResult: ...


class DescriptorValidator(Protocol):
    def validate(
        self, xml: str, *, descriptor_path: PurePosixPath | None = None, side_effect_run: bool = False
    ) -> LintResult: ...
    def validate_project(
        self, xml: str, *, descriptor_path: PurePosixPath | None = None, files: ProjectReader | None = None
    ) -> tuple[LintResult, IncludeGraphResult]: ...


class ProjectReader(Protocol):
    """The two reads used for both the original and the proposed model."""

    def read_project_file(self, path: PurePosixPath, *, max_bytes: int | None = None) -> bytes: ...
    def read_contained_project_file(self, path: PurePosixPath, *, max_bytes: int) -> bytes: ...


class ProjectWorkspace(ProjectReader, Protocol):
    def list_project_files(self) -> tuple[PurePosixPath, ...]: ...
    def read_editable_project_file(self, path: PurePosixPath, *, max_bytes: int) -> bytes: ...


class ProjectFiles(ProjectWorkspace, Protocol):
    def create_editable_project_file(self, path: PurePosixPath, content: bytes, *, max_bytes: int) -> None: ...

    def replace_editable_project_file(
        self, path: PurePosixPath, previous: bytes, updated: bytes, *, max_bytes: int
    ) -> bool: ...


class BoundedExecutor(Protocol):
    def execute(self, request: BoundedExecutionRequest) -> BoundedExecutionEvidence: ...


class BoundedExecutionPolicy(Protocol):
    def diagnostics(
        self, document: DmJsonDocumentV1, project: tuple[DmJsonDocumentV1, ...] = ()
    ) -> tuple[Diagnostic, ...]: ...


class ExternalEffectsDetector(Protocol):
    def effects(self) -> tuple[ExternalEffect, ...]:
        """The statements of the bound project that reach outside its directory."""
        ...


class ProjectRunner(Protocol):
    def run(
        self,
        params: tuple[ProjectParam, ...],
        timeout_seconds: int,
        proof: BuildArtifact | None = None,
        *,
        build_outcome: Literal[BuildOutcome.READY, BuildOutcome.READY_WITH_GAPS] | None = None,
        source_commit: str | None = None,
    ) -> ProjectRunExecution:
        """Run the project; source_commit is written to the record verbatim, null when no install names one."""
        ...
