# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Phase 2 of the linter: the engine's own parser as final authority.

DescriptorParser.parse runs the full parser dispatch + Pydantic + nesting +
cross-field validation without generating anything. It is fail-fast (first
ValueError wins), so it only runs when phase 1 found no errors — anything it
still catches becomes a DM000 diagnostic (a lint rule gap worth closing)."""

from enum import Enum
from pathlib import Path

from datamimic_ce.authoring.domain.diagnostics import DiagnosticLocation, diagnostic_location
from datamimic_ce.authoring.domain.rule_catalog import RuleSeverity
from datamimic_ce.authoring.domain.xml_diagnostics import Diagnostic
from datamimic_ce.errors import ParserValidationError

RULE_ENGINE_PARSE = "DM000"

# Client credentials are an execution concern; structural fields remain mandatory.
_CREDENTIAL_FIELDS = {"host", "port", "database", "user", "password"}


class AttributeErrorKind(Enum):
    MISSING = "missing"
    EXTRA = "extra_forbidden"

    @classmethod
    def parse(cls, value: object) -> "AttributeErrorKind | None":
        try:
            return cls(value)
        except ValueError:
            return None


def _is_pure_credential_error(error: ValueError) -> bool:
    if not isinstance(error, ParserValidationError) or not error.validation_errors:
        return False
    for detail in error.validation_errors:
        location = detail.get("loc")
        if (
            AttributeErrorKind.parse(detail.get("type")) is not AttributeErrorKind.MISSING
            or not isinstance(location, tuple | list)
            or len(location) != 1
            or location[0] not in _CREDENTIAL_FIELDS
        ):
            return False
    return True


def run_engine_parse(
    descriptor_path: Path, *, logical_path: str | None = None, message_note: str = ""
) -> Diagnostic | None:
    """None when the engine accepts the descriptor, else one DM000 diagnostic with the engine's own location."""
    from datamimic_ce.engine.dsl.api import DescriptorParser
    from datamimic_ce.engine.io.api import load_connection_profile

    try:
        from datamimic_ce.engine.runtime.api import runtime_environment

        DescriptorParser.parse(
            descriptor_path,
            None,
            runtime_environment(),
            profile_loader=load_connection_profile,
        )
    except (ValueError, FileNotFoundError) as err:
        if isinstance(err, ValueError) and _is_pure_credential_error(err):
            return None  # DB credentials are wired at run time, not a lint error
        location = diagnostic_location(err.location) if isinstance(err, ParserValidationError) else None
        if location is None and logical_path is not None:
            location = DiagnosticLocation(file=logical_path, element="setup")
        elif location is not None and location.file is None and logical_path is not None:
            location = location.model_copy(update={"file": logical_path})
        return Diagnostic(
            rule=RULE_ENGINE_PARSE,
            severity=RuleSeverity.ERROR,
            message=f"Engine parser rejected the descriptor.{message_note}",
            fix_hint="Correct the descriptor fields and workspace-local resource configuration.",
            element="setup",
            path="/setup",
            line=location.line if location is not None else None,
            location=location,
        )
    return None
