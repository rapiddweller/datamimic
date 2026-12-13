# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Authoring adapter and application decisions recorded on 76d771c6 (#915, package B)."""

import ast
import inspect
import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
from lxml import etree

from datamimic_ce.authoring.adapters.bounded_execution_policy import CeBoundedExecutionPolicy
from datamimic_ce.authoring.adapters.catalog import CeDslCatalog, _xml_rule_catalog
from datamimic_ce.authoring.adapters.dm_json_codec import CeDmJsonCodec
from datamimic_ce.authoring.adapters.engine_check import _is_pure_credential_error
from datamimic_ce.authoring.adapters.includes import literal_include_graph
from datamimic_ce.authoring.adapters.validator import CeDescriptorValidator
from datamimic_ce.authoring.adapters.worker_reply import ReplyRefused, decode_worker_reply
from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext
from datamimic_ce.authoring.application.inspection import inspect_model
from datamimic_ce.authoring.application.project_run import _refusal_message, read_run_output
from datamimic_ce.authoring.domain.dm_json import DmJsonCodecError, DmJsonDocumentV1, DmJsonNodeV1
from datamimic_ce.authoring.domain.model_facts import InspectionScope
from datamimic_ce.authoring.domain.project_run import ExternalEffect, ExternalEffectKind
from datamimic_ce.authoring.domain.reference import AuthoringExampleReference
from datamimic_ce.authoring.domain.requests import ReferenceRequest, ReferenceTopic
from datamimic_ce.authoring.ports import ProjectFiles
from datamimic_ce.errors import ParserValidationError


@pytest.fixture(scope="module")
def expected():
    path = Path(__file__).parent / "fixtures" / "authoring_boundary_outcomes_76d771c6.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _record_read(path: str) -> bool:
    files = Mock(spec=ProjectFiles)
    files.read_contained_project_file.side_effect = FileNotFoundError
    read_run_output(files, "docs/runs/ok", path, offset=0, limit=1)
    # A missing record and an invalid path both return REJECTED. Only the former may read the record.
    return files.read_contained_project_file.called


@pytest.mark.parametrize("name", ["..csv", "...CSV"])
def test_dot_only_csv_stem_preserves_record_read_boundary(name, expected):
    # Python 3.14 ignores all leading dots when it computes PurePosixPath.suffix.
    version = "3.14" if sys.version_info >= (3, 14) else "3.11"
    assert _record_read(f"output/run/{name}") is expected["dot_stem"][version][name]


def test_record_paths(expected):
    for path, read in expected["paths"].items():
        assert _record_read(path) is read, path


def _script_message(name: str) -> str:
    effect = ExternalEffect(kind=ExternalEffectKind.EXECUTE, name=name, descriptor="datamimic.xml")
    return _refusal_message((effect,))


def test_script_origin_messages(expected):
    for name, message in expected["scripts"].items():
        assert _script_message(name) == message, name


def test_script_origin_does_not_hide_string_dispatch_in_a_regex():
    # The regex in #1030 produced the same messages. Only a structural check detects that review finding.
    tree = ast.parse(inspect.getsource(_refusal_message))
    assert not any(
        isinstance(node, ast.Attribute) and node.attr in {"search", "match", "fullmatch"} for node in ast.walk(tree)
    )


def _example(name: str) -> list[str]:
    result = CeDslCatalog(CeDmJsonCodec()).reference(ReferenceRequest(topic=ReferenceTopic.EXAMPLES, name=name))
    if not result.ok:
        return []
    assert result.entries
    entry = result.entries[0]
    assert isinstance(entry, AuthoringExampleReference) and entry.project
    return [node.attrib["name"] for node in etree.fromstring(entry.project.entry_xml.encode()).iter("generate")]


def test_example_products_and_rule_owners(expected):
    for name, products in expected["examples"].items():
        assert _example(name) == products, name
    owners = {rule.rule_id: rule.owner.value for rule in _xml_rule_catalog()}
    for rule, owner in expected["owners"].items():
        assert owners[rule] == owner


def _decimal_codes(kind: str, granularity: str) -> list[str]:
    key = DmJsonNodeV1(kind="key", properties={"name": "x", "type": kind, "granularity": granularity})
    doc = DmJsonDocumentV1(root=DmJsonNodeV1(kind="setup", children=(key,)))
    return [item.code.value for item in CeBoundedExecutionPolicy().diagnostics(doc)]


def test_decimal_policy(expected):
    for kind, granularity, codes in expected["decimal"]:
        assert _decimal_codes(kind, granularity) == codes


def test_include_kind_and_deferral(tmp_path, expected):
    (tmp_path / "step.xml").write_text("<setup/>", encoding="utf-8")
    (tmp_path / "step.properties").write_text("x=1", encoding="utf-8")
    for uri, defer, outcome in expected["includes"]:
        root = etree.fromstring(f'<setup><include uri="{uri}"/></setup>')
        errors = []
        graph = literal_include_graph(root, tmp_path / "entry.xml", defer_dynamic=defer, collect_failure=errors.append)
        assert [len(graph), [str(error) for error in errors]] == outcome, uri


def _repeated_include_codes() -> list[str]:
    files = Mock(spec=ProjectFiles)
    entry = b"<setup>" + b'<include uri="step.xml"/>' * 3 + b"</setup>"
    files.read_project_file.side_effect = [entry, b"<setup/>", b'{"version":"5.0"}']
    return [item.code for item in inspect_model(files, frozenset(), InspectionScope()).diagnostics]


def test_repeated_include_is_reported_once(expected):
    assert _repeated_include_codes() == expected["repeated"]


def test_namespaced_element_refusal(expected):
    for xml, message in expected["namespace"].items():
        with pytest.raises(DmJsonCodecError) as refused:
            CeDmJsonCodec().decompile(xml)
        assert str(refused.value) == message


def _credential_error(field: str, kind: str) -> bool:
    error = ParserValidationError("invalid attribute")
    error.validation_errors = ({"loc": (field,), "type": kind},)
    return _is_pure_credential_error(error)


def test_credential_error_boundary(expected):
    for field, kind, result in expected["credentials"]:
        assert _credential_error(field, kind) is result


def test_validation_does_not_duplicate_attribute_errors(tmp_path, expected):
    workspace = AuthoringWorkspaceContext(tmp_path)
    validator = CeDescriptorValidator(workspace, profile_loader=workspace.load_connection_profile)
    for xml, rules in expected["validation"].items():
        assert [d.rule for d in validator.validate(xml).diagnostics] == rules, xml


def test_worker_reply_refusals(expected):
    for payload, reason in expected["replies"]:
        with pytest.raises(ReplyRefused) as refused:
            decode_worker_reply(json.dumps(payload).encode())
        assert str(refused.value) == reason
