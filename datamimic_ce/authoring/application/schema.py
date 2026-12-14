# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Project schemas from actual DTOs and the injected CE descriptor contract."""

from typing import assert_never

from pydantic import JsonValue, TypeAdapter

from datamimic_ce.authoring.domain.diagnostics import Diagnostic
from datamimic_ce.authoring.domain.dm_json import DmJsonNodeV1
from datamimic_ce.authoring.domain.environments import ConfiguredEnvironmentBinding
from datamimic_ce.authoring.domain.expectations import ExpectationIntent
from datamimic_ce.authoring.domain.field_references import FieldReferencesResult
from datamimic_ce.authoring.domain.model_overview import ModelOverviewResult
from datamimic_ce.authoring.domain.requests import (
    AuthoringSchemaId,
    BuildRequestV5,
    BuildResult,
    CompileDocumentRequest,
    CompileDocumentResult,
    DecompileDocumentRequest,
    DecompileDocumentResult,
    LintRequest,
    ReadyBuild,
    RejectedBuild,
)
from datamimic_ce.authoring.ports import DmJsonDescriptorContract


def contract_schema(contract: DmJsonDescriptorContract, schema_id: AuthoringSchemaId) -> dict[str, JsonValue]:
    match schema_id:
        case AuthoringSchemaId.LINT_REQUEST:
            schema = LintRequest.model_json_schema()
        case AuthoringSchemaId.DM_JSON_DOCUMENT_V1:
            schema = contract.document_schema()
        case AuthoringSchemaId.DM_JSON_NODE_V1:
            schema = contract.project_document_schema(DmJsonNodeV1.model_json_schema())
        case AuthoringSchemaId.COMPILE_DOCUMENT_REQUEST:
            schema = contract.project_document_schema(CompileDocumentRequest.model_json_schema())
        case AuthoringSchemaId.COMPILE_DOCUMENT_RESULT:
            schema = contract.project_document_schema(TypeAdapter(CompileDocumentResult).json_schema())
        case AuthoringSchemaId.DECOMPILE_DOCUMENT_REQUEST:
            schema = DecompileDocumentRequest.model_json_schema()
        case AuthoringSchemaId.DECOMPILE_DOCUMENT_RESULT:
            schema = contract.project_document_schema(TypeAdapter(DecompileDocumentResult).json_schema())
        case AuthoringSchemaId.BUILD_REQUEST_V5:
            schema = BuildRequestV5.model_json_schema()
        case AuthoringSchemaId.READY_BUILD:
            schema = contract.project_document_schema(ReadyBuild.model_json_schema())
        case AuthoringSchemaId.REJECTED_BUILD:
            schema = contract.project_document_schema(RejectedBuild.model_json_schema())
        case AuthoringSchemaId.BUILD_RESULT:
            schema = contract.project_document_schema(TypeAdapter(BuildResult).json_schema())
        case AuthoringSchemaId.EXPECTATION_INTENT:
            schema = TypeAdapter(ExpectationIntent).json_schema()
        case AuthoringSchemaId.ENVIRONMENT_BINDING:
            schema = TypeAdapter(ConfiguredEnvironmentBinding).json_schema()
        case AuthoringSchemaId.DIAGNOSTIC:
            schema = Diagnostic.model_json_schema()
        case AuthoringSchemaId.MODEL_OVERVIEW_RESULT_V1:
            schema = ModelOverviewResult.model_json_schema()
        case AuthoringSchemaId.FIELD_REFERENCES_RESULT_V1:
            schema = FieldReferencesResult.model_json_schema()
        case _:
            assert_never(schema_id)
    return TypeAdapter(dict[str, JsonValue]).validate_python(schema)
