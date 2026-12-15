# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Lazy CE catalog projection; declarations never claim execution or delivery."""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING

from pydantic import JsonValue, TypeAdapter

from datamimic_ce.authoring.domain.acceptance_contract import BRACES_COUNT_MAX_COUNT, nested_count_scope
from datamimic_ce.authoring.domain.build_rules import authoring_rule_catalog
from datamimic_ce.authoring.domain.capabilities import (
    AttributeCapability,
    AuthoringElementCapability,
    ConverterCapability,
    DslCatalogSnapshot,
    ElementPropertyCapability,
    EntityCapability,
    ExpectationCapability,
    ExporterTargetCapability,
    GeneratorCapability,
    GeneratorParameterCapability,
    NumericDistributionCapability,
    SourceConsumerCapability,
    SourceDistributionCapability,
    SourceFamilyCapability,
    SourceSuffixCapability,
    TargetFamilyCapability,
)
from datamimic_ce.authoring.domain.diagnostics import RuleCatalogEntry, RuleOwner
from datamimic_ce.authoring.domain.dm_json import DmJsonDocumentV1, DmJsonNodeV1
from datamimic_ce.authoring.domain.expectations import (
    ExactCountExpectation,
    ExpectationIntent,
    ExpectationIntentKind,
    ProductRowsSubject,
    expectation_example,
)
from datamimic_ce.authoring.domain.proof import ForeignKeyRole, IdentifierRole, ProductRoleDeclaration
from datamimic_ce.authoring.domain.reference import (
    AuthoringAssemblyReference,
    AuthoringExampleReference,
    AuthoringIndexReference,
    AuthoringLearningReference,
    AuthoringVariantReference,
    ProjectStarter,
    ReferenceLookupResult,
    ReferenceNotFound,
    ReferenceResult,
)
from datamimic_ce.authoring.domain.requests import BuildRequestV5, ReferenceRequest, ReferenceTopic
from datamimic_ce.errors import ATTRIBUTE_ESCAPE, FILE_LOOKUP_PATTERN, SCRIPT_IMPORT_FIX

if TYPE_CHECKING:
    from datamimic_ce.authoring.ports import DmJsonDescriptorContract
    from datamimic_ce.domains.api import FieldSpec
    from datamimic_ce.domains.api import GeneratorCapability as DomainGeneratorCapability


_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


def _one_line(text: object) -> str:
    """Collapse a model description to a single summary line."""
    return " ".join(text.split()) if isinstance(text, str) else ""


def _expectation_index_entries(schema: dict[str, JsonValue]) -> tuple[AuthoringIndexReference, ...]:
    """Name every expectation kind with the description Pydantic took from its live model docstring."""
    discriminator = schema.get("discriminator")
    mapping = discriminator.get("mapping") if isinstance(discriminator, dict) else None
    if not isinstance(mapping, dict):
        return ()
    definitions = schema.get("$defs")
    entries = []
    for name, reference in sorted(mapping.items()):
        definition_name = str(reference).rsplit("/", 1)[-1]
        definition = definitions.get(definition_name) if isinstance(definitions, dict) else None
        description = definition.get("description") if isinstance(definition, dict) else None
        summary = _one_line(description) or f"Check {name}."
        entries.append(AuthoringIndexReference(name=name, summary=summary))
    return tuple(entries)


# Blind agents read the memstore example first and built a readback for rows of another product (e06).
_EXAMPLE_ROUTES = (
    "nested: rows made from the rows of another product (rows for each parent row, some of the rows, or a "
    "match on its values) are a <generate> inside that product's <generate>; the keys copy parent.<field> "
    f"and no memstore is needed. {nested_count_scope('id')} {BRACES_COUNT_MAX_COUNT} "
    "memstore: a later product that copies every row of a product exactly once, or a <variable source> in a later "
    "step that reads every stored row."
)


class _Example(StrEnum):
    STARTER = "starter"
    NESTED = "nested"
    MEMSTORE = "memstore"


def _exporter_capabilities() -> tuple[ExporterTargetCapability, ...]:
    from datamimic_ce.engine.dsl.api import DIAGNOSTIC_EXPORTERS
    from datamimic_ce.engine.io.api import buffered_exporter_names

    exporters = [ExporterTargetCapability(name=name, output_kind="file") for name in buffered_exporter_names()]
    exporters.extend(ExporterTargetCapability(name=name, output_kind="diagnostic") for name in DIAGNOSTIC_EXPORTERS)
    return tuple(sorted(exporters, key=lambda value: value.name))


class CeDslCatalog:
    def __init__(self, descriptor_contract: DmJsonDescriptorContract) -> None:
        self._codec = descriptor_contract
        self._snapshot: DslCatalogSnapshot | None = None
        self._revision: tuple[int, int] | None = None

    @staticmethod
    def exporter_names() -> frozenset[str]:
        """Resolve targets without loading schemas, generators and entity specifications."""
        return frozenset(exporter.name for exporter in _exporter_capabilities())

    def snapshot(self) -> DslCatalogSnapshot:
        from datamimic_ce.engine.dsl.api import registry_revision, rule_registry_revision

        revision = (registry_revision(), rule_registry_revision())
        if self._snapshot is None or revision != self._revision:
            self._snapshot = self._build_snapshot()
            self._revision = revision
        return self._snapshot

    def _build_snapshot(self) -> DslCatalogSnapshot:
        from datamimic_ce.authoring.domain.schema import content_property_names, element_attribute_fields
        from datamimic_ce.domains.api import iter_generator_capabilities as domain_generators
        from datamimic_ce.domains.api import list_entity_specs
        from datamimic_ce.engine.dsl.api import (
            canonical_tag,
            get_element_definition,
            get_valid_children,
            list_element_tags,
        )
        from datamimic_ce.engine.dsl.vocabulary.enums.converter_enums import ConverterEnum
        from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import (
            NumberDistribution,
            SourceDistribution,
            is_positional_number_sequence,
        )
        from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
            source_capabilities,
        )
        from datamimic_ce.engine.io.api import client_export_operations
        from datamimic_ce.engine.runtime.api import iter_generator_capabilities

        schema = _JSON_OBJECT.validate_python(self._codec.document_schema())
        definitions = _JSON_OBJECT.validate_python(schema["$defs"])
        union = _JSON_OBJECT.validate_python(definitions["DmJsonNodeV1"])
        discriminator = _JSON_OBJECT.validate_python(union["discriminator"])
        mapping = TypeAdapter(dict[str, str]).validate_python(discriminator["mapping"])
        elements = []
        for tag in sorted({canonical_tag(tag) for tag in list_element_tags()}):
            definition = get_element_definition(tag)
            assert definition is not None
            fields = element_attribute_fields(tag)
            children = get_valid_children(tag, canonical=True)
            content_names = content_property_names(fields, definition.content_attributes)
            node_schema = _JSON_OBJECT.validate_python(definitions[mapping[tag].removeprefix("#/$defs/")])
            node_properties = _JSON_OBJECT.validate_python(node_schema["properties"])
            elements.append(
                AuthoringElementCapability(
                    name=tag,
                    aliases=tuple(sorted(definition.aliases)),
                    attributes=tuple(
                        ElementPropertyCapability(
                            name=name,
                            xml_name=field.alias or name,
                            required=field.is_required(),
                            description=field.description or "",
                        )
                        for name, field in fields.items()
                        if name not in content_names
                    ),
                    children=tuple(sorted(children)) if children is not None else None,
                    singleton_children=tuple(sorted(definition.singleton_children)),
                    content_modes=definition.content_modes,
                    bounded_execution=definition.bounded_execution_profile,
                    properties_schema=_JSON_OBJECT.validate_python(node_properties["properties"]),
                )
            )
        source_facts = source_capabilities()
        suffixes = sorted({suffix.value for fact in source_facts for suffix in fact.file_formats})
        sources = []
        targets = []
        client_operations = client_export_operations()
        for element in elements:
            definition = get_element_definition(element.name)
            assert definition is not None
            if definition.client_family or definition.memory_store:
                sources.append(
                    SourceFamilyCapability(
                        name=element.name,
                        requires_client=definition.client_family,
                        consumers=tuple(
                            SourceConsumerCapability(element=fact.element, source_type=fact.source_type)
                            for fact in source_facts
                            if (fact.allows_client if definition.client_family else fact.allows_memstore)
                        ),
                    )
                )
                targets.append(
                    TargetFamilyCapability(
                        name=element.name,
                        requires_client=definition.client_family,
                        operations=("insert", *(operation.value for operation in client_operations[element.name]))
                        if definition.client_family
                        else ("insert",),
                    )
                )
        sources.append(
            SourceFamilyCapability(
                name="file",
                requires_client=False,
                consumers=tuple(
                    SourceConsumerCapability(
                        element=fact.element,
                        source_type=fact.source_type,
                        suffixes=tuple(suffix.value for suffix in fact.file_formats),
                    )
                    for fact in source_facts
                    if fact.file_formats
                ),
            )
        )
        targets.append(TargetFamilyCapability(name="file", requires_client=False, operations=("write",)))
        source_distributions: tuple[SourceDistribution, ...] = tuple(SourceDistribution)
        numeric_distributions: tuple[NumberDistribution, ...] = tuple(NumberDistribution)
        return DslCatalogSnapshot(
            element_capabilities=tuple(elements),
            generator_capabilities=tuple(
                _generator(item)
                for item in sorted((*domain_generators(), *iter_generator_capabilities()), key=lambda item: item.name)
            ),
            converter_capabilities=tuple(
                ConverterCapability(name=item.value) for item in sorted(ConverterEnum, key=lambda item: item.value)
            ),
            entities=tuple(
                EntityCapability(
                    name=spec.entity, attribute_capabilities=tuple(_attribute(field) for field in spec.attributes)
                )
                for spec in sorted(list_entity_specs(), key=lambda spec: spec.entity)
            ),
            source_family_capabilities=tuple(sorted(sources, key=lambda value: value.name)),
            target_family_capabilities=tuple(sorted(targets, key=lambda value: value.name)),
            exporter_capabilities=_exporter_capabilities(),
            source_suffix_capabilities=tuple(
                SourceSuffixCapability(
                    name=suffix,
                    consumers=tuple(
                        SourceConsumerCapability(element=fact.element, source_type=fact.source_type)
                        for fact in source_facts
                        if any(value.value == suffix for value in fact.file_formats)
                    ),
                )
                for suffix in suffixes
            ),
            source_distributions=tuple(
                SourceDistributionCapability(name=item.value, requires_full_pool=item.loads_all)
                for item in sorted(source_distributions, key=lambda item: item.value)
            ),
            numeric_distributions=tuple(
                NumericDistributionCapability(name=item.value, single_process_only=is_positional_number_sequence(item))
                for item in sorted(numeric_distributions, key=lambda item: item.value)
            ),
            expectations=tuple(
                ExpectationCapability(name=name) for name in sorted(kind.value for kind in ExpectationIntentKind)
            ),
        )

    def _project(self, name: _Example) -> ProjectStarter:
        document, acceptance = _example(name)
        return ProjectStarter(entry_xml=self._codec.compile(document).xml, acceptance=acceptance)

    def reference(self, request: ReferenceRequest) -> ReferenceLookupResult:
        if request.name is None:
            return self._topic(request)
        if request.topic == ReferenceTopic.OVERVIEW:
            return ReferenceNotFound(
                topic=request.topic,
                name=request.name,
                content="The overview topic has no named entries.",
                available_names=(),
            )
        result = self._topic(request)
        if result.rules if result.rules is not None else result.entries:
            return result
        listing = self._topic(ReferenceRequest(topic=request.topic))
        available = (
            tuple(str(rule.rule_id) for rule in listing.rules)
            if listing.rules is not None
            else tuple(entry.name for entry in listing.entries or ())
        )
        return ReferenceNotFound(
            topic=request.topic, name=request.name, content=result.content, available_names=available
        )

    def _topic(self, request: ReferenceRequest) -> ReferenceResult:
        match request.topic:
            case ReferenceTopic.OVERVIEW:
                return ReferenceResult(
                    topic=request.topic,
                    content=(
                        "Persist the project model as datamimic.xml and its expectations in acceptance/build.json. "
                        "DM JSON is a transient agent representation for drafting or editing one XML file; "
                        "compile it to XML before Build. "
                        "Codec support, parser validity, bounded evidence and external delivery are separate claims. "
                        "Project data files (*.ent.csv, *.wgt.csv): "
                        "datamimic authoring reference --topic learning --name data_files. "
                        "A row of a second file by a key (a join): "
                        "datamimic authoring reference --topic learning --name lookup. "
                        "Write a primary-key field as <id> and every other field as <key>; a database sink table "
                        'comes from createTable="true", with the <id> fields as its primary key: '
                        "datamimic authoring reference --topic learning --name database_sink. "
                        f"{SCRIPT_IMPORT_FIX} In an XML file: {ATTRIBUTE_ESCAPE}; DM JSON takes a raw <."
                    ),
                    next_topics=tuple(topic for topic in ReferenceTopic if topic != ReferenceTopic.OVERVIEW),
                )
            case ReferenceTopic.RULES:
                rules = tuple(
                    rule
                    for rule in (*authoring_rule_catalog(), *_xml_rule_catalog())
                    if request.name is None or str(rule.rule_id) == request.name
                )
                return ReferenceResult(
                    topic=request.topic,
                    name=request.name,
                    content="Build and CE XML rules with required repairs." if rules else "No matching rule.",
                    rules=rules,
                )
            case ReferenceTopic.EXPECTATIONS:
                schema = TypeAdapter(ExpectationIntent).json_schema()
                if request.name is None:
                    # The full union no longer fits the MCP result limit (#694); a named lookup still carries it.
                    return ReferenceResult(
                        topic=request.topic,
                        content="Index of expectation kinds. Request one by name for its schema and usage example.",
                        entries=_expectation_index_entries(schema),
                    )
                mapping = schema["discriminator"]["mapping"]
                expectation_entries = tuple(
                    AuthoringVariantReference(
                        name=name,
                        json_schema={"$ref": reference, "$defs": _reachable_defs(reference, schema["$defs"])},
                        usage_example=expectation_example(ExpectationIntentKind(name)),
                    )
                    for name, reference in sorted(mapping.items())
                    if request.name == name
                )
                return ReferenceResult(
                    topic=request.topic,
                    name=request.name,
                    content="Expectations are transaction-scoped and are not recovered from persisted XML."
                    if expectation_entries
                    else "No matching expectation.",
                    entries=expectation_entries,
                )
            case ReferenceTopic.EXAMPLES:
                if request.name is None:
                    entries = tuple(AuthoringExampleReference(name=name, title=name) for name in _Example)
                else:
                    entries = tuple(
                        AuthoringExampleReference(name=name, title=name, project=self._project(name))
                        for name in _Example
                        if name == request.name
                    )
                return ReferenceResult(
                    topic=request.topic,
                    name=request.name,
                    content=(
                        "Native CE examples; request one by name to compile it. "
                        f"Compilation does not execute or verify its expectations. {_EXAMPLE_ROUTES}"
                    )
                    if entries
                    else "No matching example.",
                    entries=entries,
                )
            case ReferenceTopic.ASSEMBLY:
                if request.name not in (None, _Example.STARTER):
                    return ReferenceResult(
                        topic=request.topic, name=request.name, content="No matching assembly.", entries=()
                    )
                return ReferenceResult(
                    topic=request.topic,
                    name=request.name,
                    content=(
                        "Write the entry as datamimic.xml and every required expectation in acceptance/build.json, "
                        "then Build the project directory. datamimic authoring init PROJECT writes this starter."
                    ),
                    entries=(
                        AuthoringAssemblyReference(
                            name=_Example.STARTER,
                            instruction="Write these two files, Build the project and inspect its typed readiness "
                            "and evidence.",
                            starter=self._project(_Example.STARTER),
                        ),
                    ),
                )
            case ReferenceTopic.LEARNING:
                resources = (
                    AuthoringLearningReference(
                        name="migration",
                        path="docs/migrations/authoring-errors.md",
                        description="DM JSON, persisted XML, expectations, and CE verification guarantees.",
                    ),
                    AuthoringLearningReference(
                        name="context",
                        path="datamimic_ce/engine/runtime/contexts/geniter_context.py",
                        description=(
                            "Scripts use Python. Current-scope fields can resolve bare; this.field explicitly reads "
                            "the current record, parent.field its immediate parent, "
                            "and root.field the outermost record. "
                            "An existing outermost bare name wins a collision; qualify intermediate ancestor fields. "
                            "Variable records use dot access (row.field), the documented form; mapping access "
                            "(row['field'], dict(row)) also works. Nested rows need row.to_dict() for json.dumps. "
                            "rngSeed does not fix the iteration order of a set of strings, which follows the process "
                            "hash seed: iterate sorted(...), a list or a tuple. Build replays every seeded model "
                            "under three other hash seeds; that lowers the chance of a hidden set order and is no "
                            "proof. "
                            "__name__ interpolation belongs to string "
                            "and pattern attributes, not scripts."
                        ),
                    ),
                    AuthoringLearningReference(
                        name="file_sources",
                        path="docs/examples/authoring.md",
                        description=(
                            "<generate source=...> and <iterate source=...> copy every file column into each row. "
                            'where="<python bool>" keeps the rows for which it is true, before count, cyclic, '
                            "distribution and paging; without count the count is the number of kept rows, so Build "
                            "proves a product of up to max_count kept rows (default 10). where reads the row's "
                            "columns as bare names or this.<column> and must not read the clock or draw random values. "
                            "A column name with a space or a Python keyword is this['order id'] or this['class']. "
                            "Omit count when you use where=: a count above the kept rows without cyclic stops at the "
                            "kept rows, and Build cannot prove that capture complete. "
                            'columns="a, b" lists the source columns that go into the output, in that order; the '
                            "other columns stay readable by keys and scripts as row variables, and a key with the "
                            'name of an unlisted column writes it. columns="" copies none. Both apply to file '
                            "sources only (not memstore, database or sourceScripted). A field_absent expectation "
                            "proves that a column is not in the output. A filter that reads parent. or setup names "
                            'needs the older form: read the file with <variable name="row" source="..." '
                            'distribution="ordered"/> in a generate whose count is the number of data rows, and copy '
                            "each column with a key script such as row.order_id. A row of another file with the key "
                            "of the current row is a lookup, not a filter: read --topic learning --name lookup. "
                            "Build, authoring run and smoke "
                            "export write no file into the project; only datamimic run datamimic.xml writes a file "
                            "target, to output/<exportUri>/<entity>.<ext> beside datamimic.xml (without exportUri, "
                            "a new task id directory for each run)."
                        ),
                    ),
                    AuthoringLearningReference(
                        name="lookup",
                        path="tests_ce/scenarios/s31_file_lookup",
                        description=(
                            "A lookup (a join) reads the row of a second file that has the key of the current "
                            f'record. {FILE_LOOKUP_PATTERN} storage="data" holds the list of all rows, the same '
                            "list in each record. The keys of both files are text: compare text with text; int() on "
                            'one side finds no row. A <variable> is not an output field. A <nestedKey type="list" '
                            "source=...> also holds the rows, but it writes them into every output row; a nested "
                            "<generate> is a product of its own, not a lookup. <variable> has no where=, where= on a "
                            "<generate> reads only the current file row, and scripts cannot open files."
                        ),
                    ),
                    AuthoringLearningReference(
                        name="database_sink",
                        path="tests_ce/scenarios/s59_create_table",
                        description=(
                            'A database target writes rows into an existing table. createTable="true" on the '
                            "<generate> creates the missing table, once, before the first row: write no DDL file and "
                            "no <execute>. Write a primary-key field as <id> and every other field as <key>; several "
                            "<id> make a composite key, and createTable needs at least one. The root generate needs a "
                            "sqlite or postgresql <database> target such as ledger or "
                            "ledger.upsert (not .update or .delete). The columns "
                            "are the fields of the written rows; a key's type= sets the column type, else the type "
                            "of the non-null values does. Set type= on a key whose values are all null "
                            '(script="None"), of mixed types or of another type than str, int, float, bool, Decimal, '
                            "date or datetime, else I984. The run never alters a table: an existing table that "
                            "lacks a written column or has another primary key fails with I985 (extra columns are "
                            "allowed), and so does a later page with a field that the first page lacks. "
                            "Use ledger.upsert so that a second run does not fail on the primary "
                            "key. Build creates nothing and shows the CREATE TABLE in planned_operations; "
                            "run-project lists a schema side effect and needs allow_side_effects."
                        ),
                    ),
                    AuthoringLearningReference(
                        name="data_files",
                        path="tests_ce/scenarios/s24_project_data_files",
                        description=(
                            "Read a data file the task gives; do not type its values into the project. In a project "
                            "keep entity files in data/entity/, weighted files in data/weighting/ and deliberately "
                            "chosen cases in data/fixtures/; a path the task names (such as fixtures/...) stays as "
                            "given. An entity "
                            "file *.ent.csv is UTF-8, pipe-separated, with a header row. The pipe is the default "
                            'separator, so write no separator=; separator="," on a pipe file gives one merged '
                            'column. Read it row by row with <variable name="row" source="fixtures/people.ent.csv" '
                            'distribution="ordered"/> in a generate whose count is the number of data rows (or add '
                            'cyclic="true"). Without distribution a source read is shuffled. Every column is text: '
                            'cast with int(row.age). <generate name="x" source="fixtures/people.ent.csv" '
                            'distribution="ordered"/> copies every column of every row; to keep some rows or columns '
                            "with where= or columns=, read --topic learning --name file_sources; to look up a row of "
                            "another file by a key, read --topic learning --name lookup. "
                            "A weighted file *.wgt.csv "
                            'has no header and one value|weight on each line. <key name="function" '
                            'source="fixtures/functions.wgt.csv"/> draws one value by weight for each row; so does '
                            '<variable name="f" source="fixtures/functions.wgt.csv"/> with <key name="function" '
                            'script="f"/>. A headerless .wgt.csv refuses distribution="ordered", unique="true" and '
                            "<generate source=...>; <key source=...> refuses an .ent.csv. A weighted entity file "
                            '*.wgt.ent.csv has a header and a weight column: <variable name="t" '
                            'source="fixtures/tiers.wgt.ent.csv"/> draws one row by weight; read t.tier. '
                            'A .wgt.ent.csv <variable> refuses distribution="ordered": the draws do not follow the '
                            "file order."
                        ),
                    ),
                    AuthoringLearningReference(
                        name="assert_or_expectation",
                        path="datamimic_ce/engine/dsl/model/flow/commands/assert_model.py",
                        description=(
                            "Use <assert> for a rule that must stop datamimic run. A failed condition stops the run "
                            "with exit code 1 and the message, and Build rejects it with I895. Build keeps "
                            "the products that completed before the failed assert, evaluates their expectations and "
                            "lists the other checks as not_executed. An assert costs one expression for each row in "
                            "every run. It sees only the current row or the setup context. The products before it "
                            "are already written when it stops the run. Use expectations for what Build proves over "
                            "complete products: counts, unique values, foreign keys, ranges and row conditions. "
                            "Expectations cost nothing in datamimic run, because the run does not check them: a run "
                            "that breaks one exits 0. Build shows the message of an assert only when it is literal "
                            "text without {, } or __, so give each assert a short literal message that names the "
                            "rule. A ready Build ran every assert on its bounded rows, so the rule needs no second "
                            "expectation."
                        ),
                    ),
                    AuthoringLearningReference(
                        name="clock",
                        path="datamimic_ce/domains/domain_core/runtime/clock.py",
                        description=(
                            "A seeded run (rngSeed on <setup>) reads 'now' from the fixed anchor 2025-01-01 12:00:00, "
                            "not from the system clock; an unseeded run reads live UTC. Domain generators that derive "
                            "a value from 'now' use this anchor, for example the age in BirthdateGenerator. "
                            "BirthdateGenerator(min_age=1, max_age=100) returns a datetime with a random time of day "
                            "from (anchor year - max_age - 1)-MM-DD plus one day to (anchor year - min_age)-MM-DD, "
                            "both at 00:00:00. At the anchor the completed ages are min_age to max_age and the exact "
                            "age is below max_age + 1. With min_age=18 and max_age=90 the births lie from 1934-01-02 "
                            "to 2007-01-01; on 2026-11-22 the oldest possible person is 92. To set another 'now', pass "
                            'reference_now: generator="BirthdateGenerator(min_age=18, max_age=90, '
                            'reference_now=datetime.datetime(2026, 11, 22))". To prove a window, use a row_condition '
                            "such as born >= '1934-01-02' and born <= '2007-01-01'; a date literal means 00:00:00, "
                            "so to include the whole last day of a datetime field bound it with < 'the next day'."
                        ),
                    ),
                    AuthoringLearningReference(
                        name="readback_comparison",
                        path="tests_ce/scenarios/s76_readback_row_comparison",
                        description=(
                            "A Memstore readback normally proves that every producer identity appears exactly once. "
                            "For repeated rows or an order that is itself evidence, set comparison on the producer's "
                            "identifier role: multiset counts complete rows and ignores order; ordered compares row n "
                            "with row n. Keep one consumer foreign-key role that maps the identifier field, give both "
                            "products the same top-level fields, and do not expect a unique expectation from the "
                            "anchor. Build then fails on a missing row, an extra row or a reordered row."
                        ),
                    ),
                    AuthoringLearningReference(
                        name="timeseries",
                        path="datamimic_ce/engine/dsl/model/generation/timeseries.py",
                        description=(
                            "A generate window requires ISO start, end and interval together; end must follow start. "
                            "Count is the number of series (default 1). "
                            "Ticks per series are floor((end-start)/interval). "
                            "ts.now is the tick datetime, ts.step its zero-based index within the series, "
                            "and ts.series "
                            "the zero-based series index. Series run consecutively. "
                            "These clock values are deterministic; "
                            "other random fields still need rng_seed for replay. Avoid naming a field or variable ts."
                        ),
                    ),
                )
                learning_entries = tuple(
                    entry for entry in resources if request.name is None or entry.name == request.name
                )
                return ReferenceResult(
                    topic=request.topic,
                    name=request.name,
                    content="CE migration, script scope, file sources, file lookup, data files, database sink table, "
                    "assert or expectation, readback comparison, "
                    "time-series and clock guidance."
                    if learning_entries
                    else "No matching learning resource.",
                    entries=learning_entries,
                )
        raise ValueError(f"unsupported reference topic: {request.topic}")


_DEFS_PREFIX = "#/$defs/"


def _reachable_defs(reference: str, defs: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """The definitions ``reference`` needs, found through ``$ref`` links; the rest of the union is left out."""
    keep: dict[str, JsonValue] = {}
    pending = [reference]
    while pending:
        target = pending.pop()
        if not target.startswith(_DEFS_PREFIX) or target[len(_DEFS_PREFIX) :] in keep:
            continue
        name = target[len(_DEFS_PREFIX) :]
        keep[name] = defs[name]
        pending.extend(_refs(defs[name]))
    return keep


def _refs(node: JsonValue) -> list[str]:
    if isinstance(node, dict):
        reference = node.get("$ref")
        found = [reference] if isinstance(reference, str) else []
        return found + [ref for value in node.values() for ref in _refs(value)]
    if isinstance(node, list):
        return [ref for item in node for ref in _refs(item)]
    return []


def _generator(item: DomainGeneratorCapability) -> GeneratorCapability:
    details = tuple(
        GeneratorParameterCapability(
            name=parameter.name,
            type=parameter.type,
            default=parameter.default,
            summary=parameter.summary,
        )
        for parameter in item.parameters
    )
    return GeneratorCapability(
        name=item.name,
        parameters=tuple(detail.name for detail in details),
        parameter_details=details,
    )


def _attribute(field: FieldSpec) -> AttributeCapability:
    return AttributeCapability(
        name=field.name,
        data_type=field.data_type,
        description=field.description,
        children=tuple(_attribute(child) for child in field.children),
    )


def _example(name: _Example) -> tuple[DmJsonDocumentV1, BuildRequestV5]:
    producer = DmJsonNodeV1(
        kind="generate",
        properties={"name": "rows", "count": "2", **({"target": "CSV"} if name is _Example.STARTER else {})},
        children=(DmJsonNodeV1(kind="key", properties={"name": "id", "generator": "IncrementGenerator"}),),
    )
    children: tuple[DmJsonNodeV1, ...] = (producer,)
    expectations: tuple[ExactCountExpectation, ...] = (
        ExactCountExpectation(subject=ProductRowsSubject(product="rows"), count=2),
    )
    roles: tuple[ProductRoleDeclaration, ...] = ()
    if name is _Example.MEMSTORE:
        roles = (
            ProductRoleDeclaration(product="rows", field="id", role=IdentifierRole()),
            ProductRoleDeclaration(
                product="readback", field="id", role=ForeignKeyRole(parent_product="rows", parent_field="id")
            ),
        )
        producer = producer.model_copy(update={"properties": {**producer.properties, "target": "mem"}})
        children = (
            DmJsonNodeV1(kind="memstore", properties={"id": "mem"}),
            producer,
            DmJsonNodeV1(
                kind="generate",
                properties={
                    "name": "readback",
                    "source": "mem",
                    "source_entity": "rows",
                    "distribution": "ordered",
                },
                children=(DmJsonNodeV1(kind="key", properties={"name": "id", "script": "this.id"}),),
            ),
        )
        expectations += (ExactCountExpectation(subject=ProductRowsSubject(product="readback"), count=2),)
    elif name is _Example.NESTED:
        roles = (
            ProductRoleDeclaration(product="rows", field="id", role=IdentifierRole()),
            ProductRoleDeclaration(
                product="children", field="row_id", role=ForeignKeyRole(parent_product="rows", parent_field="id")
            ),
        )
        child = DmJsonNodeV1(
            kind="generate",
            properties={"name": "children", "count": "{1 if id % 2 == 1 else 0}"},
            children=(DmJsonNodeV1(kind="key", properties={"name": "row_id", "script": "parent.id"}),),
        )
        children = (
            DmJsonNodeV1(kind="generate", properties=producer.properties, children=(*producer.children, child)),
        )
        expectations += (ExactCountExpectation(subject=ProductRowsSubject(product="children"), count=1),)
    return (
        DmJsonDocumentV1(root=DmJsonNodeV1(kind="setup", properties={"rng_seed": 7}, children=children)),
        BuildRequestV5(expectations=expectations, product_roles=roles, sample_rows=5),
    )


def _xml_rule_catalog() -> tuple[RuleCatalogEntry, ...]:
    from datamimic_ce.authoring.domain.rule_catalog import (
        CSV_SEPARATOR_MISMATCH,
        RuleSeverity,
        authoring_rule_definition,
    )
    from datamimic_ce.authoring.domain.rules import ALL_RULES

    delivery = authoring_rule_definition("DM407")
    definitions = (
        *[rule.definition for rule in ALL_RULES],
        delivery,
        CSV_SEPARATOR_MISMATCH,
    )
    return tuple(
        RuleCatalogEntry(
            rule_id=definition.id,
            category="delivery" if definition is delivery else "xml",
            severity="error"
            if definition.severity is RuleSeverity.ERROR
            else "warning"
            if definition.severity is RuleSeverity.WARNING
            else "info",
            description=definition.explanation,
            applicability="Build delivery policy." if definition is delivery else "Raw XML lint.",
            owner=RuleOwner.SAFETY if definition is delivery else RuleOwner.VALIDATION,
            remediation=definition.fix_hint,
            title=definition.title,
            provenance=definition.provenance,
            valid_example=definition.valid_example,
            invalid_example=definition.invalid_example,
            advisory_severity=definition.advisory_severity.value if definition.advisory_severity else None,
            blocks_verification=definition.blocks_verification,
        )
        for definition in sorted(definitions, key=lambda definition: definition.id)
    )
