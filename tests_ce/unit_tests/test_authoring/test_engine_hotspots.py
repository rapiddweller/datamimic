# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Engine and authoring outcomes recorded on 2f4e7b83 (#915)."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from lxml import etree

from datamimic_ce.authoring.adapters.bounded_execution_policy import CeBoundedExecutionPolicy
from datamimic_ce.authoring.adapters.dm_json_codec import CeDmJsonCodec
from datamimic_ce.authoring.adapters.dryrun import neutralize_for_dry_run
from datamimic_ce.authoring.adapters.generation_planning import CapturePlan
from datamimic_ce.authoring.adapters.includes import literal_include_graph
from datamimic_ce.authoring.adapters.validator import CeDescriptorValidator
from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext
from datamimic_ce.authoring.application.build import BuildPreflight
from datamimic_ce.authoring.domain.requests import PROJECT_ENTRY_PATH, RejectedBuild
from datamimic_ce.engine.dsl.api import DescriptorParser
from datamimic_ce.engine.io.api import load_connection_profile
from datamimic_ce.engine.runtime.contexts.context import SetupContext
from datamimic_ce.engine.runtime.tasks.sources.length import set_data_source_length

FIXTURE = Path(__file__).parent / "fixtures/engine_hotspots_2f4e7b83.json"


def _parse(path, xml):
    return DescriptorParser.parse_xml(xml, path, None, "production", profile_loader=load_connection_profile)


def _lengths(path):
    root = _parse(path, '<setup><generate name="rows" script="rows"/></setup>')
    stmt = root.sub_statements[0]
    ctx = Mock(spec=SetupContext)
    ctx.root = ctx
    ctx.data_source_len = {}
    ctx.evaluate_python_expression.side_effect = [[1, 2, 3], [], None]
    results = []
    for ctx.within_generate in (False, True, False, True, False):
        results.append(
            [
                set_data_source_length(ctx, stmt),
                ctx.evaluate_python_expression.call_count,
                list(ctx.data_source_len.values()),
            ]
        )
    return results


def _includes(path):
    (path.parent / "a.xml").write_text('<setup><include uri="b.xml"/><include uri="bad.xml"/></setup>')
    (path.parent / "b.xml").write_text("<setup/>")
    (path.parent / "bad.xml").write_text("<setup>")
    entry = etree.fromstring('<setup><include uri="a.xml"/><include uri="a.xml"/></setup>')
    errors = []
    graph = literal_include_graph(entry, path, collect_failure=errors.append)
    return [
        [[step.uri, list(step.chain)] for step in graph.values()],
        [[list(e.chain), list(e.position)] for e in errors],
    ]


def _bounds(path):
    plan = CapturePlan(2, allow_side_effects=False)
    root = _parse(
        path,
        '<setup><generate name="a" count="1"/><generate name="b" count="2"/>'
        '<generate name="c" minCount="1" maxCount="3"/></setup>',
    )
    neutralize_for_dry_run(root, plan=plan)
    return [[s.name, g.limit, g.use_limit] for s, g in plan.generations.items()]


def _preflight(path, xml, acceptance):
    if xml is not None:
        path.write_text(xml)
    if acceptance is not None:
        (path.parent / "acceptance").mkdir()
        (path.parent / "acceptance/build.json").write_text(acceptance)
    files = AuthoringWorkspaceContext(path.parent, descriptor_path=PROJECT_ENTRY_PATH)
    validator = CeDescriptorValidator(files, profile_loader=load_connection_profile)
    result = BuildPreflight(CeDmJsonCodec(), validator, CeBoundedExecutionPolicy()).check(files)
    diagnostics = [d.model_dump(mode="json", exclude_none=True) for d in result.diagnostics]
    if isinstance(result, RejectedBuild):
        return [result.phase, diagnostics]
    return [result.execution.max_count, result.verification.deterministic_replay, diagnostics]


VALID = '<setup rngSeed="7"><generate name="rows" count="2"><key name="id" constant="1"/></generate></setup>'
CASES = {
    "weights": (
        '<setup><generate name="rows" count="1"><key name="k" weights="1"/></generate></setup>',
        '{"version":"5.0"}',
    ),
    "partial": ('<setup><generate name="rows" minCount="1"/></setup>', '{"version":"5.0"}'),
    "missing": (None, None),
    "syntax": ("<setup>", "{}"),
    "required": ('<setup>\n<generate name="rows"/>\n</setup>', '{"version":"5.0"}'),
    "exclusive": (
        '<setup><generate name="rows" count="1"><key name="id" constant="1" script="2"/></generate></setup>',
        '{"version":"5.0"}',
    ),
    "attribute": ('<setup><generate name="rows" count="1" bad="1"/></setup>', '{"version":"5.0"}'),
    "limit": (VALID, '{"version":"5.0","max_count":1}'),
    "seeded": (VALID, '{"version":"5.0"}'),
}


@pytest.mark.parametrize("case", [*CASES, "lengths", "includes", "bounds"])
def test_engine_outcomes(tmp_path, case):
    path = tmp_path / PROJECT_ENTRY_PATH
    probes = {"lengths": _lengths, "includes": _includes, "bounds": _bounds}
    actual = probes[case](path) if case in probes else _preflight(path, *CASES[case])
    assert actual == json.loads(FIXTURE.read_text())[case]
