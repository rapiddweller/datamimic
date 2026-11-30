# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Internal XML lint findings; the validator projects them to the public Authoring diagnostic."""

from pydantic import BaseModel, Field

from datamimic_ce.authoring.domain.diagnostics import DiagnosticLocation
from datamimic_ce.authoring.domain.rule_catalog import RuleSeverity


class Diagnostic(BaseModel):
    """One finding, always actionable: what is wrong AND what to do differently."""

    rule: str  # e.g. "DM301"
    severity: RuleSeverity
    message: str
    fix_hint: str  # never empty — the agent's next edit
    element: str  # tag, e.g. "generate"
    path: str  # lxml getpath, e.g. "/setup/generate[2]/key[3]"
    name: str | None = None  # name/id attribute of the element, if present
    line: int | None = None  # legacy 1-based line; location is the shared shape
    location: DiagnosticLocation | None = None
    docs: str | None = None  # e.g. "reference://element/generate" — resolvable via the reference tool
    # A fix built from element, attribute and schema names only; Build may show it because it holds no value.
    names_only_fix: str | None = Field(default=None, exclude=True)
    # The registered values of the attribute, shown by Build as allowed_values; the written value is never in it.
    allowed_names: tuple[str, ...] | None = Field(default=None, exclude=True)
    attribute: str | None = Field(default=None, exclude=True)


class LintResult(BaseModel):
    ok: bool  # True when no ERROR diagnostics (warnings/hints allowed)
    file: str | None = None  # legacy file of the linted descriptor
    location: DiagnosticLocation | None = None  # the same shape Build uses; file only at this level
    counts: dict[str, int] = Field(default_factory=dict)  # per-severity totals (pre-truncation)
    diagnostics: list[Diagnostic] = Field(default_factory=list)
    truncated: int = 0  # diagnostics dropped beyond the caller's cap

    @classmethod
    def from_diagnostics(
        cls,
        diagnostics: list[Diagnostic],
        *,
        file: str | None = None,
        location_file: str | None = None,
        max_diagnostics: int | None = None,
    ) -> "LintResult":
        counts: dict[str, int] = {}
        for diag in diagnostics:
            counts[diag.severity.value] = counts.get(diag.severity.value, 0) + 1
        kept = diagnostics if max_diagnostics is None else diagnostics[:max_diagnostics]
        return cls(
            ok=counts.get(RuleSeverity.ERROR.value, 0) == 0,
            file=file,
            location=DiagnosticLocation(file=location_file) if location_file is not None else None,
            counts=counts,
            diagnostics=kept,
            truncated=len(diagnostics) - len(kept),
        )

    def summary(self) -> str:
        parts = [
            f"{self.counts.get(sev.value, 0)} {sev.value}{'s' if self.counts.get(sev.value, 0) != 1 else ''}"
            for sev in RuleSeverity
            if self.counts.get(sev.value, 0)
        ]
        return ", ".join(parts) if parts else "no findings"


def _diagnostic_dicts(diagnostics: list[Diagnostic], detailed: bool) -> list[dict[str, object]]:
    """Serialize diagnostics to dicts, optionally filtering to concise fields.

    Args:
        diagnostics: List of Diagnostic objects
        detailed: If True, return full diagnostic dicts; if False, only concise fields

    Returns:
        List of diagnostic dicts (rule, severity, line, location, message, fix_hint when detailed=False)
    """
    concise_fields = ("rule", "severity", "line", "location", "message", "fix_hint")
    out: list[dict[str, object]] = []
    for diag in diagnostics:
        data: dict[str, object] = diag.model_dump()
        msg = data.get("message", "")
        if isinstance(msg, str):
            data["message"] = msg[:300]  # truncate long messages
        if not detailed:
            data = {key: data[key] for key in concise_fields if key in data}
        out.append(data)
    return out
