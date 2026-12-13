# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Preserve the complete ordered diagnostics from 5c193035 while the DSL owns exhaustion."""

import json
from itertools import product
from pathlib import Path

import pytest

from datamimic_ce.authoring.adapters.linter import lint_source
from datamimic_ce.authoring.domain.rules import best_practice
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import declared_source_can_exhaust

CASES = [
    " ".join(
        f'{name}="{value}"'
        for name, value in zip(("distribution", "cyclic", "weightColumn", "count"), values, strict=True)
        if value is not None
    )
    for values in product(
        (None, "", "unknown", "random", "ordered", "cumulated", " random "),
        (None, "true", "false", "bad"),
        (None, "", "w"),
        (None, "2", "{2}"),
    )
]
FIXTURE = Path(__file__).parent / "fixtures" / "source_distribution_outcomes_5c193035.json"
EXPECTED = json.loads(FIXTURE.read_text(encoding="utf-8"))


def _xml(attributes: str) -> str:
    return f'<setup rngSeed="1"><generate name="g" source="rows.csv" {attributes}/></setup>'


@pytest.mark.parametrize("attributes", CASES)
def test_source_distribution_diagnostics(attributes: str) -> None:
    expected = [EXPECTED["diagnostics"][index] for index in EXPECTED["cases"][attributes]]
    assert [d.model_dump(mode="json") for d in lint_source(_xml(attributes)).diagnostics] == expected


def test_dm316_follows_the_dsl_exhaustion_decision(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate a DSL that rules out exhaustion for a previously unknown spelling."""
    xml = _xml('distribution="unknown" count="2"')
    assert [d.rule for d in lint_source(xml).diagnostics] == ["DM105", "DM316"]

    def exhaustion(raw: str | None, *, cyclic: bool | None, weight_column: str | None) -> bool | None:
        return declared_source_can_exhaust(
            "cumulated" if raw == "unknown" else raw, cyclic=cyclic, weight_column=weight_column
        )

    monkeypatch.setattr(best_practice, "declared_source_can_exhaust", exhaustion)
    assert [d.rule for d in lint_source(xml).diagnostics] == ["DM105"]
