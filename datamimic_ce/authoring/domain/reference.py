# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Typed reference navigation and schemas generated from public DTOs."""

from __future__ import annotations

from typing import Annotated, Literal, assert_never

from pydantic import Field, JsonValue, SerializationInfo, field_serializer

from .common import AuthoringModel, NonEmptyStrictStr
from .diagnostics import RuleCatalogEntry
from .requests import AuthoringSchemaId, BuildRequestV5, ReferenceTopic


class ProjectStarter(AuthoringModel):
    """A minimal project: the text of ``datamimic.xml`` and the content of ``acceptance/build.json``."""

    entry_xml: NonEmptyStrictStr
    acceptance: BuildRequestV5

    @field_serializer("acceptance")
    def _taught_acceptance(self, acceptance: BuildRequestV5, info: SerializationInfo) -> dict[str, object]:
        return acceptance.taught_form(info.mode)


class AuthoringAssemblyReference(AuthoringModel):
    entry_kind: Literal["assembly"] = "assembly"
    name: NonEmptyStrictStr
    instruction: NonEmptyStrictStr
    starter: ProjectStarter | None = None


class AuthoringVariantReference(AuthoringModel):
    entry_kind: Literal["expectation"] = "expectation"
    name: NonEmptyStrictStr
    json_schema: dict[str, JsonValue]
    usage_example: dict[str, JsonValue]


class AuthoringIndexReference(AuthoringModel):
    """One name and its model-derived summary, for topics whose full entries exceed the result limit."""

    entry_kind: Literal["index"] = "index"
    name: NonEmptyStrictStr
    summary: NonEmptyStrictStr


class AuthoringExampleReference(AuthoringModel):
    entry_kind: Literal["example"] = "example"
    name: NonEmptyStrictStr
    title: NonEmptyStrictStr
    project: ProjectStarter | None = None
    verification: Literal["not_executed"] = "not_executed"


class AuthoringLearningReference(AuthoringModel):
    entry_kind: Literal["learning"] = "learning"
    name: NonEmptyStrictStr
    path: NonEmptyStrictStr
    description: NonEmptyStrictStr


ReferenceEntry = Annotated[
    AuthoringAssemblyReference
    | AuthoringVariantReference
    | AuthoringIndexReference
    | AuthoringExampleReference
    | AuthoringLearningReference,
    Field(discriminator="entry_kind"),
]


class ReferenceResult(AuthoringModel):
    ok: Literal[True] = True
    topic: ReferenceTopic
    name: NonEmptyStrictStr | None = None
    content: NonEmptyStrictStr
    next_topics: tuple[ReferenceTopic, ...] = ()
    rules: tuple[RuleCatalogEntry, ...] | None = None
    entries: tuple[ReferenceEntry, ...] | None = None


class ReferenceNotFound(AuthoringModel):
    """A named reference that the topic does not hold; ``content`` is the human hint."""

    ok: Literal[False] = False
    error: Literal["reference_not_found"] = "reference_not_found"
    topic: ReferenceTopic
    name: NonEmptyStrictStr
    content: NonEmptyStrictStr
    available_names: tuple[str, ...]


ReferenceLookupResult = Annotated[ReferenceResult | ReferenceNotFound, Field(discriminator="ok")]


class AuthoringContractSchemas(AuthoringModel):
    lint_request: dict[str, JsonValue]
    dm_json_document_v1: dict[str, JsonValue]
    dm_json_node_v1: dict[str, JsonValue]
    compile_document_request: dict[str, JsonValue]
    compile_document_result: dict[str, JsonValue]
    decompile_document_request: dict[str, JsonValue]
    decompile_document_result: dict[str, JsonValue]
    build_request_v5: dict[str, JsonValue]
    ready_build: dict[str, JsonValue]
    rejected_build: dict[str, JsonValue]
    build_result: dict[str, JsonValue]
    expectation_intent: dict[str, JsonValue]
    environment_binding: dict[str, JsonValue]
    diagnostic: dict[str, JsonValue]
    model_overview_result_v1: dict[str, JsonValue]
    field_references_result_v1: dict[str, JsonValue]

    def select(self, schema_id: AuthoringSchemaId) -> dict[str, JsonValue]:
        match schema_id:
            case AuthoringSchemaId.LINT_REQUEST:
                return self.lint_request
            case AuthoringSchemaId.DM_JSON_DOCUMENT_V1:
                return self.dm_json_document_v1
            case AuthoringSchemaId.DM_JSON_NODE_V1:
                return self.dm_json_node_v1
            case AuthoringSchemaId.COMPILE_DOCUMENT_REQUEST:
                return self.compile_document_request
            case AuthoringSchemaId.COMPILE_DOCUMENT_RESULT:
                return self.compile_document_result
            case AuthoringSchemaId.DECOMPILE_DOCUMENT_REQUEST:
                return self.decompile_document_request
            case AuthoringSchemaId.DECOMPILE_DOCUMENT_RESULT:
                return self.decompile_document_result
            case AuthoringSchemaId.READY_BUILD:
                return self.ready_build
            case AuthoringSchemaId.REJECTED_BUILD:
                return self.rejected_build
            case AuthoringSchemaId.BUILD_REQUEST_V5:
                return self.build_request_v5
            case AuthoringSchemaId.EXPECTATION_INTENT:
                return self.expectation_intent
            case AuthoringSchemaId.ENVIRONMENT_BINDING:
                return self.environment_binding
            case AuthoringSchemaId.DIAGNOSTIC:
                return self.diagnostic
            case AuthoringSchemaId.BUILD_RESULT:
                return self.build_result
            case AuthoringSchemaId.MODEL_OVERVIEW_RESULT_V1:
                return self.model_overview_result_v1
            case AuthoringSchemaId.FIELD_REFERENCES_RESULT_V1:
                return self.field_references_result_v1
        assert_never(schema_id)
