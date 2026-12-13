# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Typed reference topics and lookup results."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, JsonValue, SerializationInfo, field_serializer

from .common import AuthoringModel, NonEmptyStrictStr
from .diagnostics import RuleCatalogEntry
from .requests import BuildRequestV5, ReferenceTopic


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
