# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Coordinate bounded project reads and compute the revision of the inspected inputs."""

from __future__ import annotations

import json
from dataclasses import replace
from hashlib import sha256
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from datamimic_ce.authoring.domain.common import MAX_AUTHORING_XML_LENGTH
from datamimic_ce.authoring.domain.field_impact import PropertyIncludeSite, PythonScriptFile
from datamimic_ce.authoring.domain.model_facts import InspectionScope, ModelFacts
from datamimic_ce.authoring.domain.model_overview import OverviewDiagnostic, OverviewLocation
from datamimic_ce.authoring.domain.relationships import ModelRelationshipsResult
from datamimic_ce.authoring.domain.requests import PROJECT_ACCEPTANCE_PATH, PROJECT_ENTRY_PATH, BuildRequestV5
from datamimic_ce.authoring.domain.static_descriptors import StaticDescriptors, property_keys
from datamimic_ce.authoring.projection.relationships import model_relationships

if TYPE_CHECKING:
    from datamimic_ce.authoring.ports import ProjectReader

MAX_INSPECTION_FILES = 128
_REPEATED_INCLUDE = "repeated_include"


def inspect_model(files: ProjectReader, exporters: frozenset[str], scope: InspectionScope) -> ModelFacts:
    digests: list[tuple[str, str]] = []
    descriptors = StaticDescriptors(scope)
    diagnostics: list[OverviewDiagnostic] = []
    seen: set[str] = set()

    def visit(path: PurePosixPath, active: frozenset[str]) -> bool:
        uri = path.as_posix()
        if uri in active:
            diagnostics.append(OverviewDiagnostic(code="include_cycle", location=OverviewLocation(file=uri)))
            return False
        if uri in seen:
            if not any(d.code == _REPEATED_INCLUDE for d in diagnostics):
                diagnostics.append(OverviewDiagnostic(code=_REPEATED_INCLUDE, location=OverviewLocation(file=uri)))
            return False
        if len(seen) >= MAX_INSPECTION_FILES:
            diagnostics.append(OverviewDiagnostic(code="include_limit"))
            return False
        seen.add(uri)
        try:
            data = files.read_project_file(path, max_bytes=MAX_AUTHORING_XML_LENGTH)
            if len(data) > MAX_AUTHORING_XML_LENGTH:
                raise ValueError("Descriptor too large")
            includes = descriptors.add(uri, data.decode("utf-8"))
        except (OSError, ValueError):
            diagnostics.append(OverviewDiagnostic(code="unreadable_descriptor", location=OverviewLocation(file=uri)))
            return False
        if scope.identify:
            digests.append((uri, sha256(data).hexdigest()))
        for child in includes:
            if isinstance(child, OverviewDiagnostic):
                diagnostics.append(child)
            else:
                visit(child, active | {uri})
        return True

    acceptance = None
    if visit(PROJECT_ENTRY_PATH, frozenset()):
        try:
            raw_acceptance = files.read_project_file(PROJECT_ACCEPTANCE_PATH, max_bytes=MAX_AUTHORING_XML_LENGTH)
            if scope.identify:
                digests.append((PROJECT_ACCEPTANCE_PATH.as_posix(), sha256(raw_acceptance).hexdigest()))
            acceptance = BuildRequestV5.model_validate_json(raw_acceptance)
        except (OSError, ValueError):
            diagnostics.append(
                OverviewDiagnostic(
                    code="acceptance_unavailable", location=OverviewLocation(file=PROJECT_ACCEPTANCE_PATH.as_posix())
                )
            )

    revision = sha256(json.dumps(digests).encode()).hexdigest() if scope.identify else None
    python_scripts: list[PythonScriptFile] = []
    if scope.collect_expressions:
        for script_path in descriptors.execute_python_paths():
            script_uri = script_path.as_posix()
            if len(seen) >= MAX_INSPECTION_FILES:
                python_scripts.append(
                    PythonScriptFile(
                        uri=script_uri,
                        source="",
                        unreadable_reason="Static inspection file limit reached before reading script.",
                    )
                )
                continue
            seen.add(script_uri)
            try:
                script_bytes = files.read_project_file(script_path, max_bytes=MAX_AUTHORING_XML_LENGTH)
                if len(script_bytes) > MAX_AUTHORING_XML_LENGTH:
                    raise ValueError("Script too large")
                python_scripts.append(PythonScriptFile(uri=script_uri, source=script_bytes.decode("utf-8")))
            except (OSError, ValueError):
                python_scripts.append(
                    PythonScriptFile(
                        uri=script_uri,
                        source="",
                        unreadable_reason="Executed Python helper could not be read as UTF-8 within size limit.",
                    )
                )
    properties: list[PropertyIncludeSite] = []
    if scope.lineage:
        cached: dict[str, frozenset[str] | None] = {}

        for site in descriptors.property_include_sites():
            if site.uri not in cached:
                if len(seen) >= MAX_INSPECTION_FILES:
                    cached[site.uri] = None
                else:
                    seen.add(site.uri)
                    try:
                        data = files.read_project_file(PurePosixPath(site.uri), max_bytes=MAX_AUTHORING_XML_LENGTH)
                        cached[site.uri] = property_keys(data)
                    except (OSError, ValueError):
                        cached[site.uri] = None
            keys = cached[site.uri]
            if keys is None:
                diagnostics.append(OverviewDiagnostic(code="unreadable_properties", location=site.location))
            else:
                properties.append(replace(site, keys=keys))
    return descriptors.resolve(
        exporters,
        revision=revision,
        acceptance=acceptance,
        diagnostics=tuple(diagnostics),
        python_scripts=tuple(python_scripts),
        property_includes=tuple(properties),
    )


def inspect_relationships(
    files: ProjectReader, exporters: frozenset[str], *, product: str | None, identify: bool
) -> ModelRelationshipsResult:
    """Resolve endpoints in the same scope for the saved project and a proposed revision."""
    scope = InspectionScope(product, identify=identify, relationships=True)
    return model_relationships(inspect_model(files, exporters, scope), product=product, identify=identify)
