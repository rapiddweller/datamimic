"""Weighted scalar variables preserve casting, weights and seeded replay."""

import json
from pathlib import Path

import pytest

from datamimic_ce.authoring.domain.requests import ReadyBuild
from tests_ce.authoring_project import build_project


@pytest.mark.parametrize(
    "source,flags,outcome,errors",
    json.loads((Path(__file__).parent / "fixtures/weighted_variables.json").read_text(encoding="utf-8")),
)
def test_weighted_variable_matches_5c193035(tmp_path, source, flags, outcome, errors):
    entity = source == "a.wgt.ent.csv"
    (tmp_path / source).write_text(("id|weight\n" if entity else "") + "7|1\n9|3\n", encoding="utf-8")
    script = "choice.id" if entity else "choice"
    result = build_project(
        tmp_path,
        f'<setup rngSeed="7"><generate name="rows" count="2">\n'
        f'<variable name="choice" source="{source}" {flags}/>'
        f'<key name="value" script="{script}"/></generate></setup>',
    )
    assert result.outcome == outcome, result
    assert [
        [item.code, item.phase, item.location.attribute if item.location else None]
        for item in result.diagnostics
        if item.severity == "error"
    ] == errors


def test_a_weighted_variable_gets_no_order_advice(tmp_path):
    """DM301/DM302 advised distribution="ordered" for a headerless .wgt.csv, which the variable refuses; a weighted
    read draws by weight, so no order applies (campaign at 89f304b9, e06)."""
    (tmp_path / "functions.wgt.csv").write_text("OPERATOR|80\nPLANNER|20\n", encoding="utf-8")
    xml = (
        '<setup rngSeed="7"><generate name="rows" count="4">'
        '<variable name="f" source="functions.wgt.csv"/><key name="function" script="f"/></generate></setup>'
    )

    result = build_project(tmp_path, xml)

    assert isinstance(result, ReadyBuild), result
    assert not {"DM301", "DM302"} & {item.rule for item in result.diagnostics}
