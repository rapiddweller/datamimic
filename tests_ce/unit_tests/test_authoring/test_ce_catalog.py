from pathlib import Path
from unittest.mock import Mock

from pydantic import TypeAdapter

from datamimic_ce.authoring.adapters.catalog import CeDslCatalog
from datamimic_ce.authoring.adapters.dm_json_codec import CeDmJsonCodec
from datamimic_ce.authoring.domain.capabilities import (
    CapabilityDomain,
    CapabilityFound,
    CapabilityLookupResult,
    CapabilityNotFound,
)
from datamimic_ce.authoring.domain.reference import AuthoringExampleReference, ProjectStarter, ReferenceNotFound
from datamimic_ce.authoring.domain.requests import BuildResult, ReferenceRequest, ReferenceTopic
from tests_ce.authoring_project import build_project


def _build_starter(project: Path, starter: ProjectStarter) -> BuildResult:
    project.mkdir(exist_ok=True)
    return build_project(project, starter.entry_xml, **starter.acceptance.model_dump())


def test_snapshot_is_lazy_and_ce_only():
    codec = Mock(wraps=CeDmJsonCodec())
    catalog = CeDslCatalog(codec)
    assert not codec.document_schema.called
    snapshot = catalog.snapshot()
    assert catalog.snapshot() is snapshot
    codec.document_schema.assert_not_called()
    assert not codec.compile.called
    assert snapshot.capability_names(CapabilityDomain.SOURCE_DISTRIBUTION) == ("cumulated", "ordered", "random")
    assert "kafka" not in snapshot.capability_names(CapabilityDomain.ELEMENT)
    assert snapshot.capability_names(CapabilityDomain.SOURCE_FAMILY) == ("database", "file", "memstore", "mongodb")
    found = snapshot.capability(CapabilityDomain.GENERATOR, "IncrementGenerator")
    assert isinstance(found, CapabilityFound)
    assert TypeAdapter(CapabilityLookupResult).validate_json(found.model_dump_json()) == found
    # Generator parameters stay name-only for backward compatibility; rich metadata is in parameter_details (#694).
    assert found.capability.parameters == ("start", "end", "step")
    details = {parameter.name: parameter for parameter in found.capability.parameter_details}
    assert details["start"].type == "int"
    assert details["start"].default == "1"
    assert details["start"].summary
    assert all(len(parameter.summary) <= 200 for parameter in details.values())
    assert isinstance(snapshot.capability(CapabilityDomain.ELEMENT, "kafka"), CapabilityNotFound)


def test_every_catalog_property_schema_matches_the_document_variant():
    codec = CeDmJsonCodec()
    snapshot = CeDslCatalog(codec).snapshot()
    definitions = codec.document_schema()["$defs"]
    references = definitions["DmJsonNodeV1"]["discriminator"]["mapping"]
    for tag in snapshot.capability_names(CapabilityDomain.ELEMENT):
        element = snapshot.capability(CapabilityDomain.ELEMENT, tag).capability
        variant = definitions[references[tag].removeprefix("#/$defs/")]
        assert element.properties_schema == variant["properties"]["properties"], tag


def test_entity_catalog_preserves_nested_fields_without_registry_details():
    snapshot = CeDslCatalog(CeDmJsonCodec()).snapshot()
    order = snapshot.capability(CapabilityDomain.ENTITY, "Order")
    assert isinstance(order, CapabilityFound)
    assert set(order.capability.model_dump()) == {"domain", "name", "attribute_capabilities"}
    address = next(field for field in order.capability.attribute_capabilities if field.name == "shipping_address")
    city = next(field for field in address.children if field.name == "city")
    assert city.data_type == "str"
    assert city.description


def test_listing_examples_does_not_compile_other_branches():
    codec = Mock(wraps=CeDmJsonCodec())
    catalog = CeDslCatalog(codec)
    listing = catalog.reference(ReferenceRequest(topic=ReferenceTopic.EXAMPLES))
    assert listing.entries and all(
        isinstance(entry, AuthoringExampleReference) and entry.project is None for entry in listing.entries
    )
    assert not codec.compile.called
    result = catalog.reference(ReferenceRequest(topic=ReferenceTopic.EXAMPLES, name="starter"))
    assert codec.compile.call_count == 1
    (example,) = result.entries
    assert isinstance(example, AuthoringExampleReference) and example.project is not None
    assert example.project.entry_xml
    assert example.verification == "not_executed"


def test_reference_topics_are_typed():
    catalog = CeDslCatalog(CeDmJsonCodec())
    for topic in ReferenceTopic:
        result = catalog.reference(ReferenceRequest(topic=topic))
        assert result.topic == topic
        assert result.content
        assert result.model_dump_json()
    assert catalog.reference(ReferenceRequest(topic=ReferenceTopic.EXPECTATIONS, name="exact_count")).entries


def test_snapshot_updates_after_registry_extension():
    from pydantic import BaseModel

    from datamimic_ce.engine.dsl.model.registry import (
        ElementDefinition,
        register_element_extension,
        unregister_element_extension,
    )

    class ExtensionModel(BaseModel):
        label: str

    catalog = CeDslCatalog(CeDmJsonCodec())
    before = catalog.snapshot()
    register_element_extension(ElementDefinition("catalog-extension", ExtensionModel, None))
    try:
        after = catalog.snapshot()
        assert after is not before
        found = after.capability(CapabilityDomain.ELEMENT, "catalog-extension")
        assert found.ok
        assert found.capability.attributes[0].name == "label"
        assert found.capability.bounded_execution.strategy == "unsupported"
    finally:
        unregister_element_extension("catalog-extension")
    assert "catalog-extension" not in catalog.snapshot().capability_names(CapabilityDomain.ELEMENT)


def test_discovery_matches_runtime_owners():
    from dataclasses import asdict

    from datamimic_ce.domains.api import iter_generator_capabilities as domain_generators
    from datamimic_ce.engine.dsl.api import ConverterEnum
    from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import NumberDistribution
    from datamimic_ce.engine.io.api import buffered_exporter_names
    from datamimic_ce.engine.runtime.api import iter_generator_capabilities as runtime_generators

    snapshot = CeDslCatalog(CeDmJsonCodec()).snapshot()
    generators = sorted((*domain_generators(), *runtime_generators()), key=lambda item: item.name)
    assert snapshot.capability_names(CapabilityDomain.GENERATOR) == tuple(item.name for item in generators)
    for entry, owner in zip(snapshot.generator_capabilities, generators, strict=True):
        assert entry.parameters == tuple(p.name for p in owner.parameters)
        assert tuple(p.model_dump() for p in entry.parameter_details) == tuple(asdict(p) for p in owner.parameters)
    assert set(snapshot.capability_names(CapabilityDomain.CONVERTER)) == {value.value for value in ConverterEnum}
    assert set(snapshot.capability_names(CapabilityDomain.NUMERIC_DISTRIBUTION)) == {
        value.value for value in NumberDistribution
    }
    assert {
        value.name for value in snapshot.exporter_capabilities if value.output_kind == "file"
    } == buffered_exporter_names()


def test_memstore_example_compiles_only_requested_branch():
    codec = Mock(wraps=CeDmJsonCodec())
    result = CeDslCatalog(codec).reference(ReferenceRequest(topic=ReferenceTopic.EXAMPLES, name="memstore"))
    assert codec.compile.call_count == 1
    (example,) = result.entries
    assert isinstance(example, AuthoringExampleReference) and example.project is not None
    assert len(example.project.acceptance.expectations) == 2
    assert 'sourceEntity="rows"' in example.project.entry_xml


def test_named_assembly_reference_echoes_the_requested_name():
    catalog = CeDslCatalog(CeDmJsonCodec())
    named = catalog.reference(ReferenceRequest(topic=ReferenceTopic.ASSEMBLY, name="starter"))
    unnamed = catalog.reference(ReferenceRequest(topic=ReferenceTopic.ASSEMBLY))
    assert named.name == "starter"
    assert [entry.name for entry in named.entries or ()] == ["starter"]
    assert unnamed.name is None


def test_unknown_named_reference_does_not_return_another_entry():
    catalog = CeDslCatalog(CeDmJsonCodec())
    for topic in (
        ReferenceTopic.ASSEMBLY,
        ReferenceTopic.EXAMPLES,
        ReferenceTopic.EXPECTATIONS,
        ReferenceTopic.LEARNING,
    ):
        result = catalog.reference(ReferenceRequest(topic=topic, name="missing"))
        assert isinstance(result, ReferenceNotFound)
        assert result.name == "missing" and "missing" not in result.available_names


def test_every_published_self_contained_example_builds(tmp_path):
    from datamimic_ce.authoring import create_authoring_application
    from datamimic_ce.authoring.domain.requests import ReadyBuild

    application = create_authoring_application(workspace_root=tmp_path)
    listing = application.reference(ReferenceRequest(topic=ReferenceTopic.EXAMPLES))
    assert listing.entries
    for entry in listing.entries:
        (example,) = application.reference(ReferenceRequest(topic=ReferenceTopic.EXAMPLES, name=entry.name)).entries
        assert isinstance(example, AuthoringExampleReference) and example.project is not None
        result = _build_starter(tmp_path / entry.name, example.project)
        assert isinstance(result, ReadyBuild), (entry.name, result)


def test_guide_reference_query_returns_buildable_assembly(tmp_path):
    import json
    import re

    from typer.testing import CliRunner

    from datamimic_ce.authoring.domain.requests import ReadyBuild
    from datamimic_ce.interfaces.cli import app

    guide = (Path(__file__).parents[3] / "AGENTS.md").read_text()
    command = re.search(r"`datamimic (authoring reference --topic assembly --name [a-z]+)`", guide)
    assert command is not None
    response = CliRunner().invoke(app, command[1].split())
    assert response.exit_code == 0, response.stdout

    payload = json.loads(response.stdout)
    assert payload["entries"]
    starter = ProjectStarter.model_validate(payload["entries"][0]["starter"])
    assert isinstance(_build_starter(tmp_path, starter), ReadyBuild)


def test_taught_acceptance_omits_max_count(tmp_path):
    """The starters teach the wire form agents copy: omit max_count, never send null.

    CE before #426 and EE Build v4 reject a null max_count."""
    import json

    from typer.testing import CliRunner

    from datamimic_ce.authoring.domain.requests import BuildRequestV5
    from datamimic_ce.interfaces.cli import app

    runner = CliRunner()
    queries = (
        ("--topic", "assembly", "--name", "starter"),
        ("--topic", "examples", "--name", "starter"),
        ("--topic", "examples", "--name", "memstore"),
    )
    for query in queries:
        response = runner.invoke(app, ["authoring", "reference", *query])
        assert response.exit_code == 0, response.stdout
        [entry] = json.loads(response.stdout)["entries"]
        acceptance = (entry.get("starter") or entry["project"])["acceptance"]
        assert "max_count" not in acceptance, query
        assert BuildRequestV5.model_validate(acceptance).max_count is None
