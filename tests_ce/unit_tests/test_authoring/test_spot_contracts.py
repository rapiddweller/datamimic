# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Architecture contracts for the structural and business-rule SPOTs."""

from typing import Literal

import pytest
from pydantic import BaseModel, Field

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.domain.capabilities import CapabilityDomain
from datamimic_ce.engine.dsl.api import element_vocabulary
from datamimic_ce.engine.dsl.model.constraints import (
    KEY_DISTRIBUTION_VALUES,
    SOURCE_DISTRIBUTION_VALUES,
    Constraint,
    RequiredOneOf,
    element_constraints,
    registered_rule_tags,
    resolved_values,
    serialize_constraints,
)
from datamimic_ce.engine.dsl.model.registry import (
    ElementDefinition,
    canonical_tag,
    element_aliases,
    get_element_definition,
    get_model_class,
    get_valid_children,
    list_element_tags,
    register_element_extension,
    unregister_element_extension,
)
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import EL_GENERATE, EL_ITERATE
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import NumberDistribution, SourceDistribution


def test_structural_and_rule_registries_cover_the_same_ce_surface() -> None:
    assert registered_rule_tags() == frozenset(list_element_tags())


def test_child_vocabulary_preserves_xml_spellings_and_canonical_membership() -> None:
    raw = get_valid_children(EL_ITERATE)
    assert raw is not None and {"id", "key", "iterate", "generate"} <= raw
    assert get_valid_children(EL_GENERATE, canonical=True) == raw - {"id", "iterate"}
    assert get_valid_children("while", canonical=True) is None
    assert get_valid_children("assert", canonical=True) == set()
    assert get_valid_children("not-an-element", canonical=True) == set()
    raw.clear()
    fresh = get_valid_children(EL_GENERATE)
    assert fresh is not None and "id" in fresh


def test_child_aliases_follow_extension_registration_and_snapshot_mutation() -> None:
    parent, tag, alias = "extension-parent", "extension-child", "extension-alias"
    register_element_extension(ElementDefinition(parent, None, None, allowed_children=frozenset({alias})))
    try:
        assert get_valid_children(parent, canonical=True) == {alias}
        child = ElementDefinition(tag, None, None, aliases=frozenset({alias}))
        register_element_extension(child)
        try:
            aliases = element_aliases()
            assert aliases[alias] == tag
            aliases[alias] = "changed"
            assert get_element_definition(alias) is child
            assert get_valid_children(parent) == {alias}
            assert get_valid_children(parent, canonical=True) == {tag}
        finally:
            unregister_element_extension(tag)
        assert get_element_definition(alias) is None
        assert get_valid_children(parent, canonical=True) == {alias}
    finally:
        unregister_element_extension(parent)


def test_builtin_models_select_rules_from_the_central_registry() -> None:
    for tag in list_element_tags():
        if canonical_tag(tag) != tag:
            continue
        model = get_model_class(tag)
        model_rules = model.model_json_schema().get("constraints", []) if model is not None else []
        assert model_rules == serialize_constraints(element_constraints(tag)), (
            f"<{tag}> model rules drifted from the rule registry"
        )


def test_business_rules_only_reference_attributes_owned_by_their_model() -> None:
    """A central fact must not make CLI/MCP recommend an attribute the tag rejects."""
    for tag in list_element_tags():
        model = get_model_class(tag)
        if model is None:
            assert not element_constraints(tag)
            continue

        model_attributes = {field.alias or name for name, field in model.model_fields.items()}
        referenced: set[str] = set()
        for fact in serialize_constraints(element_constraints(tag)):
            for collection_name in ("attrs", "needs", "excludes", "unless"):
                referenced.update(fact.get(collection_name, ()))
            for attribute_name in ("attr", "when_attr"):
                attribute = fact.get(attribute_name)
                if attribute is not None:
                    referenced.add(attribute)

        assert referenced <= model_attributes, (
            f"<{tag}> rules reference attributes outside its model: {sorted(referenced - model_attributes)}"
        )


def test_distribution_projections_use_the_central_runtime_derived_facts() -> None:
    snapshot = create_authoring_application().capabilities()
    source_values = resolved_values(SOURCE_DISTRIBUTION_VALUES)
    number_values = resolved_values(KEY_DISTRIBUTION_VALUES)

    assert source_values == frozenset(member.value for member in SourceDistribution)
    assert number_values == frozenset(member.value for member in NumberDistribution)
    assert snapshot.capability_names(CapabilityDomain.SOURCE_DISTRIBUTION) == tuple(sorted(source_values))
    assert snapshot.capability_names(CapabilityDomain.NUMERIC_DISTRIBUTION) == tuple(sorted(number_values))

    for tag in ("generate", "iterate", "variable", "nestedKey", "reference"):
        assert SOURCE_DISTRIBUTION_VALUES in element_constraints(tag)
    for tag in ("key", "id"):
        assert KEY_DISTRIBUTION_VALUES in element_constraints(tag)


def test_schema_and_reference_project_alias_specific_central_rules() -> None:
    generate_rules = element_constraints(EL_GENERATE)
    iterate_rules = element_constraints(EL_ITERATE)
    assert iterate_rules != generate_rules

    expected = serialize_constraints(iterate_rules)
    index = element_vocabulary()
    iterate_schema = index.get(EL_ITERATE)
    assert iterate_schema is not None and iterate_schema.rule_schema() == expected
    document_schema = create_authoring_application().document_schema()
    definitions = document_schema["$defs"]
    node_ref = definitions["DmJsonNodeV1"]["discriminator"]["mapping"][canonical_tag(EL_ITERATE)]
    assert definitions[node_ref.removeprefix("#/$defs/")]["x-datamimic-constraints"] == serialize_constraints(
        generate_rules
    )
    generate_schema = index.get(EL_GENERATE)
    assert generate_schema is not None
    attrs = {"name": "orders", "count": "1"}
    assert generate_schema.violations(attrs) == ()
    (failure,) = iterate_schema.violations(attrs)
    assert failure.required == ("source",)
    with pytest.raises(ValueError, match="requires a 'source'"):
        iterate_schema.check(attrs)
    generate_schema.check(attrs)
    capability = create_authoring_application().capability(CapabilityDomain.ELEMENT, canonical_tag(EL_ITERATE))
    assert capability.ok
    assert EL_ITERATE in capability.capability.aliases
    assert {field.xml_name for field in capability.capability.attributes} >= {"source"}


def test_extension_rules_are_registered_once_and_project_without_model_copies() -> None:
    tag = "synthetic-rule-spot"
    rules: tuple[Constraint, ...] = (RequiredOneOf(frozenset(("source",))),)

    class SyntheticModel(BaseModel):
        source: str | None = None

    register_element_extension(ElementDefinition(tag, SyntheticModel, None), rules)
    try:
        schema = element_vocabulary().get(tag)
        assert schema is not None and schema.rule_schema() == serialize_constraints(rules)
        (missing,) = schema.violations({})
        assert missing.required == ("source",)
        assert not schema.violations({"source": "input.csv"})
        application = create_authoring_application()
        assert application.capability(CapabilityDomain.ELEMENT, tag).ok
        definitions = application.document_schema()["$defs"]
        ref = definitions["DmJsonNodeV1"]["discriminator"]["mapping"][tag]
        assert definitions[ref.removeprefix("#/$defs/")]["x-datamimic-constraints"] == serialize_constraints(rules)
    finally:
        unregister_element_extension(tag)


def test_extension_registration_rolls_back_structure_and_rules_atomically(monkeypatch: pytest.MonkeyPatch) -> None:
    from datamimic_ce.engine.dsl.model.constraints import registry as rule_registry

    tag = "synthetic-atomic-extension"
    alias = "synthetic-atomic-alias"
    original_register = rule_registry.register_extension_constraints

    def fail_for_alias(registered_tag: str, constraints: tuple[Constraint, ...]) -> None:
        if registered_tag == alias:
            raise RuntimeError("forced second-half failure")
        original_register(registered_tag, constraints)

    monkeypatch.setattr(rule_registry, "register_extension_constraints", fail_for_alias)

    with pytest.raises(RuntimeError, match="forced second-half failure"):
        register_element_extension(ElementDefinition(tag, None, None, aliases=frozenset({alias})))

    assert get_element_definition(tag) is None
    assert get_element_definition(alias) is None
    assert tag not in registered_rule_tags()
    assert alias not in registered_rule_tags()


def test_extension_unregistration_rolls_back_rules_atomically(monkeypatch: pytest.MonkeyPatch) -> None:
    from datamimic_ce.engine.dsl.model.constraints import registry as rule_registry

    tag = "synthetic-unregister-extension"
    alias = "synthetic-unregister-alias"
    rules: tuple[Constraint, ...] = (RequiredOneOf(frozenset(("source",))),)
    register_element_extension(ElementDefinition(tag, None, None, aliases=frozenset({alias})), rules)
    original_unregister = rule_registry.unregister_extension_constraints

    def fail_for_alias(registered_tag: str) -> None:
        if registered_tag == alias:
            raise RuntimeError("forced second-half failure")
        original_unregister(registered_tag)

    monkeypatch.setattr(rule_registry, "unregister_extension_constraints", fail_for_alias)
    try:
        with pytest.raises(RuntimeError, match="forced second-half failure"):
            unregister_element_extension(tag)

        assert get_element_definition(tag) is not None
        assert get_element_definition(alias) is not None
        assert element_constraints(tag) is rules
        assert element_constraints(alias) is rules
    finally:
        monkeypatch.undo()
        unregister_element_extension(tag)


def test_extension_aliases_share_read_only_fields_within_one_vocabulary_revision() -> None:
    class Output(BaseModel):
        operation: Literal["print"] = Field(alias="xmlName")
        copies: int | None = None

    tag, alias = "sample-output", "sample-print"
    before = element_vocabulary()
    register_element_extension(ElementDefinition(tag, Output, None, aliases=frozenset({alias})))
    try:
        current = element_vocabulary()
        assert before.get(alias) is None
        assert current is element_vocabulary()
        written, canonical = current.get(alias), current.get(tag)
        assert written is not None and canonical is not None
        assert written.attributes is canonical.attributes
        assert written.resolve_property("xmlName") == written.resolve_property("operation") == "operation"
        assert written.resolve_property("unknown") is None
        assert written.properties["operation"] is written.attributes["xmlName"]
        assert not written.attributes["xmlName"].integer
        assert written.attributes["copies"].integer
        with pytest.raises(TypeError):
            written.properties["operation"] = written.properties["copies"]
    finally:
        unregister_element_extension(tag)
    assert element_vocabulary().get(alias) is None
    assert current.get(alias) is written
