# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import json
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from bson import ObjectId

from datamimic_ce.engine.runtime.tasks.generate.workers.worker_protocol import (
    PacketRefused,
    RequestReferences,
    SuccessResult,
    WireLimits,
    decode_request,
    decode_result,
    encode_request,
    encode_result,
)
from datamimic_ce.errors import ErrorCode, IssueCode

LIMITS = WireLimits(max_bytes=256 * 1024, max_items=1024)
REFERENCES = RequestReferences(
    descriptors=frozenset({"step-occurrence-2", "definitions-occurrence-1"}),
    properties=frozenset({"parse-properties"}),
    profiles=frozenset({"resolved-profiles"}),
    rdbms_configs=frozenset({"current"}),
    mongodb_configs=frozenset({"previous"}),
    symbols=frozenset({"normalize-v1"}),
    components=frozenset({"sequence"}),
    component_states=frozenset({("sequence", "extension-state")}),
    identifier_states=frozenset({"ids-checkpoint"}),
    demographic_states=frozenset({"demographics-checkpoint"}),
)
CHUNK = {"task_id": "task", "plan_id": "plan", "worker_id": 2}


def _request_document():
    return {
        "protocol_version": 1,
        "kind": "generate_chunk",
        "descriptor": {
            "snapshot_ref": "step-occurrence-2",
            "logical_stack": ["project/datamimic.xml", "project/steps/accounts.xml"],
            "statement_path": [2, 0],
            "statement_kind": "generate",
            "statement_name": "accounts",
            "sha256": "ab" * 32,
            "properties_ref": "parse-properties",
            "profiles_ref": None,
            "runtime_environment": "production",
        },
        "invocation": {
            "chunk": dict(CHUNK),
            "total_count": 5,
            "worker_count": 2,
            "start": 3,
            "stop": 5,
            "page_size": 1,
        },
        "checkpoint": {
            "defaults": {
                "descriptor_dir": "project/steps",
                "separator": "|",
                "line_separator": "\n",
                "encoding": "utf-8",
                "locale": "en_US",
                "dataset": "",
                "variable_prefix": "",
                "variable_suffix": "",
                "source_scripted": None,
                "use_mp": True,
                "num_process": 2,
                "test_mode": False,
                "report_logging": True,
                "within_generate": False,
            },
            "randomness": {
                "seed": 7,
                "entropy_hex": "01" * 32,
                "derivation_version": 1,
                "root_stream": "fresh",
                "call_stream": "absent",
                "step_key": "second include",
                "generator_key": None,
            },
            "properties": {"currency": "EUR"},
            "globals": {},
            "namespace": {"status": "active", "old_db": {"$client": {"scope": "setup", "token": 0}}},
            "namespace_bindings": [
                {"kind": "symbol", "name": "normalizer", "symbol_id": "normalize-v1", "arguments": {}},
            ],
            "source_lengths": [{"source": "input.csv", "selector": None, "type_name": None, "length": 5}],
            "memstores": [
                {"name": "cache", "products": [{"name": "owners", "rows": [{"id": 2}, {"id": 1}]}]},
            ],
            "clients": [
                {"token": 0, "kind": "mongodb", "config_ref": "previous"},
                {"token": 1, "kind": "rdbms", "config_ref": "current"},
            ],
            "current_clients": [{"name": "db", "client": {"scope": "setup", "token": 1}}],
            "components": [
                {
                    "component_id": "sequence",
                    "definition_ref": "definitions-occurrence-1",
                    "definition_path": [2, 0, 1],
                    "cache_binding": "account_sequence",
                    "arguments": {"name": "account_id", "source": {"$client": {"scope": "generator", "token": 1}}},
                    "state": {
                        "kind": "sequence_reservation_v1",
                        "plan_id": "plan",
                        "block_start": 100,
                        "reserved_count": 6,
                        "page": None,
                    },
                },
            ],
            "identifier_state_ref": None,
            "demographic_state_ref": None,
        },
    }


def _success_document():
    return {
        "protocol_version": 1,
        "kind": "success",
        "chunk": dict(CHUNK),
        "products": [
            {"name": "z", "rows": [{"z": 2, "a": "first"}, {"z": 1}]},
            {"name": "a", "rows": []},
        ],
        "produced_count": 2,
        "exports": [
            {"product_name": "z", "export_uri": "files/z", "targets": ["csv", "json"], "worker_ids": [2]},
        ],
    }


def _bytes(document):
    return json.dumps(document, separators=(",", ":")).encode("ascii")


def _request():
    return decode_request(_bytes(_request_document()), LIMITS, REFERENCES)


def test_request_round_trip_and_deterministic_bytes():
    request = _request()
    expected = _bytes(_request_document())
    assert encode_request(request, LIMITS, REFERENCES) == expected
    decoded = decode_request(expected, LIMITS, REFERENCES)
    assert decoded == request
    assert encode_request(decoded, LIMITS, REFERENCES) == expected


def test_nested_client_refs_keep_retired_tokens_and_graph_identity():
    document = _request_document()
    context = document["checkpoint"]
    retired = {"$client": {"scope": "setup", "token": 0}}
    context["properties"]["options"] = {"clients": [retired]}
    context["globals"]["old"] = retired
    context["namespace"]["direct"] = retired
    context["namespace"]["literal"] = {"$object": retired}
    context["namespace_bindings"][0]["arguments"] = {"client": {"$client": {"scope": "namespace", "token": 0}}}
    context["components"][0]["arguments"]["options"] = {"$tuple": [{"$client": {"scope": "generator", "token": 0}}]}
    context["clients"][0]["kind"] = "rdbms"
    refs = replace(REFERENCES, rdbms_configs=frozenset({"previous", "current"}))
    decoded = decode_request(_bytes(document), LIMITS, refs)
    checkpoint = decoded.checkpoint
    setup_ref = checkpoint.properties["options"]["clients"][0]
    assert setup_ref == checkpoint.globals["old"] == checkpoint.namespace["direct"]
    assert (setup_ref.scope, setup_ref.token) == ("setup", 0)
    assert checkpoint.namespace["literal"] == retired
    helper_ref = checkpoint.namespace_bindings[0].arguments["client"]
    generator_ref = checkpoint.components[0].arguments["options"][0]
    assert (helper_ref.scope, helper_ref.token) == ("namespace", 0)
    assert (generator_ref.scope, generator_ref.token) == ("generator", 0)
    assert len({setup_ref, helper_ref, generator_ref}) == 3
    assert checkpoint.current_clients[0].client.token == 1
    assert [(entry.token, entry.config_ref) for entry in checkpoint.clients] == [(0, "previous"), (1, "current")]
    assert decode_request(encode_request(decoded, LIMITS, refs), LIMITS, refs) == decoded


@pytest.mark.parametrize(
    ("reference", "path"),
    [
        ({"scope": "generator", "token": 0}, r"checkpoint is malformed"),
        ({"scope": "setup", "token": 999}, r"checkpoint is malformed"),
        ({"scope": "setup", "token": True}, r"checkpoint.properties is malformed"),
        ({"scope": "setup", "token": 0, "private": 1}, r"checkpoint.properties is malformed"),
    ],
)
def test_malformed_or_wrong_graph_client_refs_are_refused(reference, path):
    document = _request_document()
    document["checkpoint"]["properties"]["options"] = [{"$client": reference}]
    with pytest.raises(PacketRefused, match=path):
        decode_request(_bytes(document), LIMITS, REFERENCES)


def test_client_refs_cannot_be_returned_in_rows():
    result = _success_document()
    result["products"][0]["rows"][0]["ref"] = {"$client": {"scope": "setup", "token": 0}}
    with pytest.raises(PacketRefused, match="success is malformed"):
        decode_result(_bytes(result), _request(), LIMITS)


def test_known_owner_snapshots_and_component_definition_occurrence_round_trip():
    document = _request_document()
    document["descriptor"]["profiles_ref"] = "resolved-profiles"
    document["checkpoint"]["identifier_state_ref"] = "ids-checkpoint"
    document["checkpoint"]["demographic_state_ref"] = "demographics-checkpoint"
    decoded = decode_request(_bytes(document), LIMITS, REFERENCES)
    component = decoded.checkpoint.components[0]
    assert component.definition_ref != decoded.descriptor.snapshot_ref
    assert component.cache_binding == "account_sequence"
    assert encode_request(decoded, LIMITS, REFERENCES) == _bytes(document)


def test_same_error_code_carries_distinct_factory_identity_and_state():
    common = {
        "kind": "diagnostic",
        "code": "E006",
        "issue_code": None,
        "location": None,
        "message": "public",
        "hint": None,
        "build_reason": None,
        "build_remediation": None,
    }
    document = {
        "protocol_version": 1,
        "kind": "failure",
        "chunk": dict(CHUNK),
        "error": {**common, "factory": {"id": "missing_memstore_product", "product_type": "orders"}},
        "causes": [{**common, "factory": {"id": "invalid_source"}}],
    }
    request = _request()
    outcome = decode_result(_bytes(document), request, LIMITS)
    assert outcome.error.code is outcome.causes[0].code is ErrorCode.INVALID_SOURCE
    assert outcome.error.factory.product_type == "orders"
    assert outcome.error.factory.id != outcome.causes[0].factory.id
    assert decode_result(encode_result(outcome, request, LIMITS), request, LIMITS) == outcome


@pytest.mark.parametrize(
    ("code", "factory"),
    [
        ("E001", {"id": "invalid_dataset", "dataset": "missing"}),
        ("E009", {"id": "generator_config", "constructor_reason": "requires a width"}),
        (
            "E011",
            {"id": "parser_validation", "validation_errors": [{"loc": ["count", 0], "type": "value", "msg": "bad"}]},
        ),
        ("E002", {"id": "invalid_locale", "path": "profile", "request_hash": "digest", "details": {}, "locale": "xx"}),
        ("invalid_constraints", {"id": "domain", "path": "profile", "request_hash": "digest", "details": {"width": 2}}),
    ],
)
def test_class_specific_error_factory_facts_round_trip(code, factory):
    document = {
        "protocol_version": 1,
        "kind": "failure",
        "chunk": dict(CHUNK),
        "error": {
            "kind": "diagnostic",
            "code": code,
            "issue_code": None,
            "location": None,
            "message": "public",
            "hint": None,
            "factory": factory,
            "build_reason": None,
            "build_remediation": None,
        },
        "causes": [],
    }
    request = _request()
    expected = _bytes(document)
    assert encode_result(decode_result(expected, request, LIMITS), request, LIMITS) == expected


def test_unseeded_request_has_no_initialized_rng_streams():
    document = _request_document()
    document["checkpoint"]["randomness"].update(seed=None, root_stream="absent")
    payload = _bytes(document)
    assert encode_request(decode_request(payload, LIMITS, REFERENCES), LIMITS, REFERENCES) == payload


@pytest.mark.parametrize(
    "state",
    [
        None,
        {"kind": "python_mt19937_v3", "words": [0] * 623 + [2**32 - 1], "index": 624, "gauss_spare": -0.25},
        {"kind": "registered_state_ref_v1", "state_ref": "extension-state"},
        {
            "kind": "sequence_reservation_v1",
            "plan_id": "plan",
            "block_start": -3,
            "reserved_count": 6,
            "page": {"skip": 3, "limit": 2, "current": 1, "end": 2},
        },
    ],
)
def test_component_state_tags(state):
    document = _request_document()
    document["checkpoint"]["components"][0]["state"] = state
    payload = _bytes(document)
    assert encode_request(decode_request(payload, LIMITS, REFERENCES), LIMITS, REFERENCES) == payload


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        ({"kind": "python_mt19937_v4"}, r"state.kind is malformed"),
        ({"kind": "registered_state_ref_v1", "state_ref": "secret"}, r"state.state_ref names an unknown reference"),
        ({"kind": "python_mt19937_v3", "words": [0] * 623, "index": 0, "gauss_spare": None}, "words is malformed"),
        ({"kind": "python_mt19937_v3", "words": [0] * 624, "index": 625, "gauss_spare": None}, "index is malformed"),
        (
            {"kind": "python_mt19937_v3", "words": [2**32] + [0] * 623, "index": 624, "gauss_spare": None},
            r"words.0 is malformed",
        ),
        (
            {
                "kind": "sequence_reservation_v1",
                "plan_id": "plan",
                "block_start": 100,
                "reserved_count": 6,
                "page": {"skip": 3, "limit": 2, "current": 106, "end": 105},
            },
            r"sequence_reservation_v1 is malformed",
        ),
    ],
)
def test_invalid_component_states(state, reason):
    document = _request_document()
    document["checkpoint"]["components"][0]["state"] = state
    with pytest.raises(PacketRefused, match=reason):
        decode_request(_bytes(document), LIMITS, REFERENCES)


def test_success_preserves_row_product_and_field_order():
    request = _request()
    expected = _bytes(_success_document())
    result = decode_result(expected, request, LIMITS)
    assert isinstance(result, SuccessResult)
    assert [product.name for product in result.products] == ["z", "a"]
    assert [row["z"] for row in result.products[0].rows] == [2, 1]
    assert list(result.products[0].rows[0]) == ["z", "a"]
    assert encode_result(result, request, LIMITS) == expected


def test_dollar_key_in_row_is_a_field_not_a_value_tag():
    document = _success_document()
    document["products"][0]["rows"] = [{"$unknown": 3}]
    request = _request()
    payload = _bytes(document)
    result = decode_result(payload, request, LIMITS)
    assert isinstance(result, SuccessResult)
    assert result.products[0].rows == [{"$unknown": 3}]
    assert encode_result(result, request, LIMITS) == payload


def test_all_portable_values_preserve_exact_type_and_bytes():
    zone = timezone(timedelta(microseconds=-57), "named offset")
    values = {
        "null": None,
        "bool": False,
        "int": -3,
        "float": -0.0,
        "string": "euro \N{EURO SIGN}, lone surrogate \udc80",
        "list": [1, "a"],
        "map": {"b": 1, "a": 2},
        "escaped-map": {"$tuple": {"$unknown": 1}},
        "tuple": (1, "a"),
        "bytes": b"\x00\xff",
        "decimal": Decimal("-0.2300"),
        "date": date(2024, 2, 29),
        "naive-datetime": datetime(2024, 2, 29, 1, 2, 3, 4, fold=1),
        "aware-datetime": datetime(2024, 2, 29, 1, 2, 3, 4, tzinfo=zone, fold=1),
        "time": time(1, 2, 3, 4, tzinfo=zone, fold=1),
        "timedelta": timedelta(days=-1, seconds=7, microseconds=3),
        "uuid": UUID("76cbb6b2-200e-4de5-a522-c8680ef4d05a"),
        "oid": ObjectId("ab" * 12),
    }
    request = _request()
    document = _success_document()
    del document["protocol_version"]
    document["products"][0]["rows"] = [values]
    result = SuccessResult.model_validate(document)
    payload = encode_result(result, request, LIMITS)
    # A round trip alone would miss a tag rename shared by both ends of the codec.
    wire = json.loads(payload)["products"][0]["rows"][0]
    assert wire["escaped-map"] == {"$object": {"$tuple": {"$object": {"$unknown": 1}}}}
    for field in ("tuple", "bytes", "decimal", "date", "time", "timedelta", "uuid", "oid"):
        assert list(wire[field]) == [f"${field}"]
    for field in ("naive-datetime", "aware-datetime"):
        assert list(wire[field]) == ["$datetime"]
    decoded = decode_result(payload, request, LIMITS)
    assert isinstance(decoded, SuccessResult)
    row = decoded.products[0].rows[0]
    assert list(row) == list(values)
    assert row == values
    assert {key: type(value) for key, value in row.items()} == {key: type(value) for key, value in values.items()}
    assert row["decimal"].as_tuple() == values["decimal"].as_tuple()
    assert row["aware-datetime"].fold == row["naive-datetime"].fold == row["time"].fold == 1
    assert row["aware-datetime"].utcoffset() == row["time"].utcoffset() == timedelta(microseconds=-57)
    assert row["aware-datetime"].tzname() == row["time"].tzname() == "named offset"
    assert encode_result(decoded, request, LIMITS) == payload


@pytest.mark.parametrize("kind", ["diagnostic", "defect", "refused"])
def test_result_error_facts_and_refusal(kind):
    result = {"protocol_version": 1, "kind": "failure", "chunk": dict(CHUNK)}
    external = {"kind": "external", "type_names": ["driver.Error", "builtins.ValueError"]}
    if kind == "diagnostic":
        result.update(
            error={
                "kind": kind,
                "code": "E013",
                "issue_code": "I199",
                "location": {
                    "element_tag": "generate",
                    "attribute": "where",
                    "descriptor_path": "steps/accounts.xml",
                    "line": 4,
                    "column": 0,
                    "include_chain": ["datamimic.xml", "middle.xml"],
                },
                "message": "public diagnostic",
                "hint": "public remediation",
                "factory": {"id": "task_config"},
                "build_reason": "assertion failed",
                "build_remediation": "correct the predicate",
            },
            causes=[external],
        )
    elif kind == "defect":
        result.update(error={"kind": kind, "cause": external}, causes=[])
    else:
        result.update(kind=kind, reason="result_limit")
    request = _request()
    payload = _bytes(result)
    decoded = decode_result(payload, request, LIMITS)
    assert decoded.kind == ("refused" if kind == "refused" else "failure")
    if kind == "diagnostic":
        assert decoded.error.code is ErrorCode.TASK_CONFIG
        assert decoded.error.issue_code is IssueCode.GENERATE_ROW_SELECTION_FILE_ONLY
    assert encode_result(decoded, request, LIMITS) == payload


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda error: error.pop("kind"), r"error\.kind is missing"),
        (lambda error: error["factory"].pop("id"), r"factory\.id is missing"),
        (lambda error: error.update(kind="private"), r"error.kind is malformed"),
        (lambda error: error.update(code="E99999"), "code"),
        (lambda error: error.update(issue_code="I99999"), "issue_code"),
        (lambda error: error.update(factory={"id": "secret"}), r"factory.id is malformed"),
        (lambda error: error.update(factory={"id": "invalid_source"}), r"diagnostic is malformed"),
        (lambda error: error.update(traceback="private"), r"diagnostic\.\* is malformed"),
    ],
)
def test_failure_accepts_only_declared_error_facts(change, reason):
    error = {
        "kind": "diagnostic",
        "code": "invalid_constraints",
        "issue_code": None,
        "location": None,
        "message": "public",
        "hint": None,
        "factory": {"id": "domain", "path": "query", "request_hash": "digest", "details": None},
        "build_reason": None,
        "build_remediation": None,
    }
    change(error)
    result = {"protocol_version": 1, "kind": "failure", "chunk": dict(CHUNK), "error": error, "causes": []}
    with pytest.raises(PacketRefused, match=reason) as refused:
        decode_result(_bytes(result), _request(), LIMITS)
    assert "private" not in str(refused.value)


@pytest.mark.parametrize("coordinates", [(0, 1), (1, 1), (2, 1)])
def test_legacy_small_plan_preserves_empty_and_descending_chunks(coordinates):
    document = _request_document()
    document["invocation"].update(
        total_count=1,
        worker_count=3,
        chunk={**CHUNK, "worker_id": coordinates[0] + 1},
        start=coordinates[0],
        stop=coordinates[1],
    )
    payload = _bytes(document)
    request = decode_request(payload, LIMITS, REFERENCES)
    assert (request.invocation.start, request.invocation.stop) == coordinates
    assert encode_request(request, LIMITS, REFERENCES) == payload


@pytest.mark.parametrize("version", [None, True, "1", 1.0, 0, 2])
def test_version_precedes_nested_shape_and_value_validation(version):
    packet = (
        b'{"protocol_version":'
        + _bytes(version)
        + b',"ignored":{"sensitive":NaN,"sensitive":null},"kind":"unregistered"}'
    )
    with pytest.raises(PacketRefused, match="version is not supported"):
        decode_request(packet, LIMITS, REFERENCES)
    with pytest.raises(PacketRefused, match="version is not supported"):
        decode_result(packet, _request(), LIMITS)


def test_unsupported_version_precedes_duplicate_top_level_non_version_fields():
    with pytest.raises(PacketRefused, match="version is not supported"):
        decode_request(b'{"protocol_version":2,"kind":null,"kind":null}', LIMITS, REFERENCES)


@pytest.mark.parametrize(
    ("packet", "reason"),
    [
        (b"", "UTF-8 JSON"),
        (b"\xff", "UTF-8 JSON"),
        (b"[]", "JSON object"),
        (b"{}", "version is not supported"),
        (b'{"protocol_version":1,"protocol_version":2}', "duplicate key"),
        (b'{"protocol_version":1,"a":{"b":1,"\\u0062":2}}', "duplicate key"),
        (b'{"protocol_version":1,"a":NaN}', "non-finite number"),
        (b'{"protocol_version":1,"a":Infinity}', "non-finite number"),
        (b'{"protocol_version":1,"a":-Infinity}', "non-finite number"),
        (b'{"protocol_version":1,"a":1e9999}', "non-finite number"),
        (b'{"protocol_version":1,"a":' + b"9" * 513 + b"}", "digit limit"),
        (b'{"protocol_version":1,"a":' + b"[" * 49 + b"null" + b"]" * 49 + b"}", "nesting limit"),
    ],
)
def test_malformed_bytes_are_refused(packet, reason):
    with pytest.raises(PacketRefused, match=reason):
        decode_request(packet, LIMITS, REFERENCES)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda doc: doc.pop("kind"), "field kind is missing"),
        (lambda doc: doc.update(kind="unregistered"), "field kind is malformed"),
        (lambda doc: doc["descriptor"].pop("statement_path"), "descriptor.statement_path is missing"),
        (lambda doc: doc["descriptor"].update(sha256="secret"), "descriptor.sha256 is malformed"),
        (lambda doc: doc["invocation"].update(page_size=0), "invocation.page_size is malformed"),
        (lambda doc: doc["invocation"].update(stop=True), "invocation.stop is malformed"),
        (lambda doc: doc["invocation"].update(start=2), "invocation is malformed"),
        (lambda doc: doc["invocation"]["chunk"].update(worker_id=3), "invocation is malformed"),
        (lambda doc: doc["checkpoint"].update(secret="hidden"), r"checkpoint\.\* is malformed"),
        (lambda doc: doc["checkpoint"]["randomness"].update(derivation_version=True), "derivation_version"),
        (lambda doc: doc["checkpoint"]["randomness"].update(derivation_version=2), "derivation_version"),
        (lambda doc: doc["checkpoint"]["randomness"].update(root_stream="absent"), "randomness is malformed"),
        (lambda doc: doc["checkpoint"]["clients"][0].update(kind="http"), "clients.0.kind"),
        (lambda doc: doc["checkpoint"]["clients"][0].update(token=1), "checkpoint is malformed"),
        (lambda doc: doc["checkpoint"]["clients"].pop(), "checkpoint is malformed"),
        (lambda doc: doc["descriptor"].update(snapshot_ref="secret"), "descriptor.snapshot_ref.*unknown reference"),
        (lambda doc: doc["descriptor"].update(profiles_ref="secret"), "descriptor.profiles_ref.*unknown reference"),
        (
            lambda doc: doc["checkpoint"].update(identifier_state_ref="secret"),
            "identifier_state_ref.*unknown reference",
        ),
        (
            lambda doc: doc["checkpoint"].update(demographic_state_ref="secret"),
            "demographic_state_ref.*unknown reference",
        ),
        (lambda doc: doc["checkpoint"]["clients"][0].update(kind="rdbms"), "config_ref.*unknown reference"),
        (
            lambda doc: doc["checkpoint"]["namespace_bindings"][0].update(symbol_id="secret"),
            "symbol_id.*unknown reference",
        ),
        (
            lambda doc: doc["checkpoint"]["components"][0].update(component_id="secret"),
            "component_id.*unknown reference",
        ),
        (
            lambda doc: doc["checkpoint"]["components"][0].update(definition_ref="secret"),
            "definition_ref.*unknown reference",
        ),
        (
            lambda doc: doc["checkpoint"]["components"][0]["state"].update(plan_id="secret"),
            "state.plan_id does not match the invocation",
        ),
    ],
)
def test_request_schema_rejects_invalid_fields_and_links(change, reason):
    document = _request_document()
    change(document)
    with pytest.raises(PacketRefused, match=reason) as refused:
        decode_request(_bytes(document), LIMITS, REFERENCES)
    assert "secret" not in str(refused.value)
    assert "hidden" not in str(refused.value)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda doc: doc.update(kind="unsupported"), "field kind is malformed"),
        (lambda doc: doc.pop("exports"), "exports is missing"),
        (lambda doc: doc["chunk"].update(plan_id="other"), "result chunk does not match"),
        (lambda doc: doc.update(produced_count=3), "count exceeds the assigned range"),
        (lambda doc: doc.update(produced_count=-1), "produced_count is malformed"),
        (lambda doc: doc["exports"][0].update(worker_ids=[1]), "success is malformed"),
        (lambda doc: doc["exports"][0].update(targets=["json", "csv"]), "exports.0 is malformed"),
        (lambda doc: doc["products"].append(doc["products"][0]), "success is malformed"),
    ],
)
def test_invalid_result_fields_and_chunk_links(change, reason):
    document = _success_document()
    change(document)
    with pytest.raises(PacketRefused, match=reason):
        decode_result(_bytes(document), _request(), LIMITS)


@pytest.mark.parametrize(
    "value",
    [
        {"$private": "secret"},
        {"$object": {"x": "secret"}},
        {"$tuple": {}},
        {"$bytes": "secret!"},
        {"$decimal": "secret"},
        {"$date": "2026-02-30"},
        {"$datetime": ["2026-11-30T00:00:00", True, None, None]},
        {"$time": ["00:00:00", 0, True, "UTC"]},
        {"$timedelta": [0, 86400, 0]},
        {"$uuid": "secret"},
        {"$oid": "!" * 24},
    ],
)
def test_malformed_tags_refuse_at_the_row_without_leaking_keys_or_values(value):
    document = _success_document()
    document["products"][0]["rows"] = [{"private_key": value}]
    with pytest.raises(PacketRefused, match=r"products\.0\.rows\.0 is malformed") as refused:
        decode_result(_bytes(document), _request(), LIMITS)
    assert "private_key" not in str(refused.value)
    assert "secret" not in str(refused.value)


@pytest.mark.parametrize("value", [{"$decimal": "sNaN"}, {"$decimal": "-Infinity"}])
def test_nonfinite_tagged_decimals_are_refused(value):
    document = _request_document()
    document["checkpoint"]["properties"]["number"] = value
    with pytest.raises(PacketRefused, match="non-finite number"):
        decode_request(_bytes(document), LIMITS, REFERENCES)


def test_bytes_limit_is_inclusive_and_takes_precedence_over_parsing():
    payload = _bytes(_request_document())
    exact = replace(LIMITS, max_bytes=len(payload))
    assert encode_request(decode_request(payload, exact, REFERENCES), exact, REFERENCES) == payload
    with pytest.raises(PacketRefused, match="byte limit"):
        decode_request(b"\xff" + payload, exact, REFERENCES)
    with pytest.raises(PacketRefused, match="byte limit"):
        encode_request(_request(), replace(exact, max_bytes=len(payload) - 1), REFERENCES)


def test_container_limit_is_inclusive():
    request = _request()
    limit = replace(LIMITS, max_items=16)
    request.checkpoint.properties["values"] = list(range(16))
    payload = encode_request(request, limit, REFERENCES)
    assert decode_request(payload, limit, REFERENCES) == request
    with pytest.raises(PacketRefused, match="container item limit"):
        decode_request(payload.replace(b",15]", b",15,16]"), limit, REFERENCES)
    request.checkpoint.properties["values"].append(16)
    with pytest.raises(PacketRefused, match="container item limit"):
        encode_request(request, limit, REFERENCES)


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        (object(), "unsupported value type"),
        ({1: "secret"}, "non-string value-map key"),
        (datetime(2026, 1, 1, tzinfo=ZoneInfo("UTC")), "fixed offset"),
        (float("nan"), "non-finite number"),
        (Decimal("NaN"), "non-finite number"),
        (10**512, "digit limit"),
        ("\ud800\udc00", "adjacent surrogate"),
        ({"\ud800\udc00": "separate from the scalar Unicode value"}, "adjacent surrogate"),
    ],
)
def test_invalid_native_values_refuse_on_encode(value, reason):
    request = _request()
    request.checkpoint.properties["secret"] = value
    with pytest.raises(PacketRefused, match=reason):
        encode_request(request, LIMITS, REFERENCES)


def test_mutable_aliases_across_maps_and_cycles_are_refused_on_encode():
    request = _request()
    shared = []
    request.checkpoint.properties["first"] = shared
    request.checkpoint.globals["second"] = shared
    with pytest.raises(PacketRefused, match="shared or cyclic"):
        encode_request(request, LIMITS, REFERENCES)
    request.checkpoint.globals.clear()
    shared.append(shared)
    with pytest.raises(PacketRefused, match="shared or cyclic"):
        encode_request(request, LIMITS, REFERENCES)
