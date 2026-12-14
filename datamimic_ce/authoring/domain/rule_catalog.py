# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.

"""Authoring rule catalog: severity, definitions, and the canonical DMxxx catalogue.

RuleDefinition IDs, fix-hints, examples, and documentation are authoring/diagnostic
metadata. The runtime engine should not depend on them.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from datamimic_ce.errors import GUIDANCE_LOOKUP_POINTER, IssueCode


class RuleSeverity(StrEnum):
    """Canonical severity vocabulary for public authoring rules."""

    ERROR = "error"
    WARNING = "warning"
    HINT = "hint"


@dataclass(frozen=True)
class RuleDefinition:
    """Immutable public metadata for one authoring evaluator.

    Evaluators only decide whether a definition applies and may add concrete
    runtime details. Identity, severity, canonical explanation, remediation and
    provenance are owned here so CLI, MCP, diagnostics and reference cannot drift.
    """

    id: str
    severity: RuleSeverity
    title: str
    explanation: str
    fix_hint: str
    provenance: str
    valid_example: str
    invalid_example: str
    advisory_severity: RuleSeverity | None = None
    blocks_verification: bool = False
    issue_code: IssueCode | None = None

    def __post_init__(self) -> None:
        if len(self.id) != 5 or not self.id.startswith("DM") or not self.id[2:].isdigit():
            raise ValueError(f"invalid authoring rule id: {self.id!r}")
        required = (
            self.title,
            self.explanation,
            self.fix_hint,
            self.provenance,
            self.valid_example,
            self.invalid_example,
        )
        if not all(value.strip() for value in required):
            raise ValueError(f"authoring rule {self.id} has empty required metadata")

    @property
    def docs(self) -> str:
        return f"reference://rules/{self.id}"

    def severity_for(self, *, advisory: bool = False) -> RuleSeverity:
        if advisory and self.advisory_severity is not None:
            return self.advisory_severity
        return self.severity


def _rule_definition(
    rule_id: str,
    severity: RuleSeverity,
    title: str,
    explanation: str,
    fix_hint: str,
    provenance: str,
    valid_example: str,
    invalid_example: str,
    advisory_severity: RuleSeverity | None = None,
    blocks_verification: bool = False,
    *,
    issue_code: IssueCode | None = None,
) -> RuleDefinition:
    return RuleDefinition(
        id=rule_id,
        severity=severity,
        title=title,
        explanation=explanation,
        fix_hint=fix_hint,
        provenance=provenance,
        valid_example=valid_example,
        invalid_example=invalid_example,
        advisory_severity=advisory_severity,
        blocks_verification=blocks_verification,
        issue_code=issue_code,
    )


# Public authoring evaluator catalog. Keep IDs stable: benchmark fixtures and
# downstream agent tooling use them as machine contracts.
_MINIMAL_GENERATE_EXAMPLE = '<generate name="g" count="1"/>'

_AUTHORING_RULE_DEFINITIONS: tuple[RuleDefinition, ...] = (
    _rule_definition(
        "DM101",
        RuleSeverity.ERROR,
        "Unknown element",
        "The descriptor uses an element outside the live CE registry.",
        "Use a registered element name.",
        "Element registry and parser dispatch contract.",
        '<setup><generate name="g" count="1"/></setup>',
        '<setup><generat name="g"/></setup>',
    ),
    _rule_definition(
        "DM102",
        RuleSeverity.ERROR,
        "Invalid child element",
        "A registered element appears under a parent that does not allow it.",
        "Move the child to an allowed parent.",
        "Element registry nesting contract.",
        '<setup><generate name="g" count="1"/></setup>',
        '<setup><key name="x" constant="1"/></setup>',
    ),
    _rule_definition(
        "DM103",
        RuleSeverity.ERROR,
        "Unknown attribute",
        "An element contains an attribute absent from its registered runtime model.",
        "Use an attribute exposed by the element model.",
        "Pydantic runtime model field contract.",
        _MINIMAL_GENERATE_EXAMPLE,
        '<generate name="g" couunt="1"/>',
        issue_code=IssueCode.PARSER_VALIDATION_FAILED,
    ),
    _rule_definition(
        "DM104",
        RuleSeverity.ERROR,
        "Missing required attribute",
        "A required runtime-model attribute is absent.",
        "Add the required attribute.",
        "Pydantic runtime model required-field contract.",
        _MINIMAL_GENERATE_EXAMPLE,
        '<generate count="1"/>',
        issue_code=IssueCode.PARSER_VALIDATION_FAILED,
    ),
    _rule_definition(
        "DM105",
        RuleSeverity.ERROR,
        "Invalid attribute value",
        "An attribute value is outside the vocabulary derived for its element context.",
        "Choose a value exposed by the element model and central constraint facts.",
        "Runtime enums and model constraint registry.",
        '<key name="x" type="int"/>',
        '<key name="x" type="integer"/>',
    ),
    _rule_definition(
        "DM106",
        RuleSeverity.ERROR,
        "Invalid root element",
        "Every DATAMIMIC descriptor must have setup as its root.",
        "Wrap the descriptor in a setup element.",
        "Setup parser root contract.",
        "<setup/>",
        _MINIMAL_GENERATE_EXAMPLE,
        issue_code=IssueCode.PARSER_INVALID_TAG,
    ),
    _rule_definition(
        "DM107",
        RuleSeverity.ERROR,
        "Leaf has children",
        "A leaf element contains child elements.",
        "Remove the child or move it to a container.",
        "Element registry nesting contract.",
        '<key name="x" constant="1"/>',
        '<key name="x" constant="1"><value>1</value></key>',
        issue_code=IssueCode.PARSER_NO_SUBELEMENTS_ALLOWED,
    ),
    _rule_definition(
        "DM201",
        RuleSeverity.ERROR,
        "Conflicting count bounds",
        "count cannot be combined with minCount or maxCount, and bounds must be ordered.",
        "Use count or a minCount/maxCount range.",
        "ModelUtil count-bound validation.",
        '<generate name="g" minCount="1" maxCount="2"/>',
        '<generate name="g" count="1" minCount="1"/>',
    ),
    _rule_definition(
        "DM202",
        RuleSeverity.ERROR,
        "Missing row cardinality",
        "A generate-like statement needs count, a count range, source or script unless "
        "another declared mode supplies cardinality.",
        "Add a supported cardinality source.",
        "EXIST_COUNT central constraint and ADR-006 count fallback.",
        _MINIMAL_GENERATE_EXAMPLE,
        '<generate name="g"/>',
    ),
    _rule_definition(
        "DM203",
        RuleSeverity.ERROR,
        "Conflicting generation modes",
        "A field must select exactly one declared value-source mode; weights additionally require values.",
        "Keep one value source and its required companions.",
        "Central generation-mode constraints.",
        '<key name="x" constant="1"/>',
        '<key name="x" constant="1" script="2"/>',
        RuleSeverity.WARNING,
    ),
    _rule_definition(
        "DM204",
        RuleSeverity.ERROR,
        "Invalid unique combination",
        "unique requires a finite pool (values, source, or generator) and must follow the element's "
        "central distribution policy. Generator-backed unique uses task-level dedup — the generator "
        "itself does not own uniqueness.",
        "Use values, source or generator as a supported pool; remove conflicting weights, cyclic or distribution. "
        'On <key>, type= alone is no pool: use values= or generator=, for example generator="StringGenerator" '
        """unique="true", or derive the text from a unique key without unique=, script="'T-' + str(this.id)".""",
        "Central unique/source compatibility facts and ADR-042.",
        '<key name="x" generator="EANGenerator()" unique="true"/>',
        '<variable name="x" values="1,2" unique="true" cyclic="true"/>',
    ),
    _rule_definition(
        "DM205",
        RuleSeverity.ERROR,
        "Conflicting source mode",
        "A gated source mode combines mutually exclusive attributes.",
        "Keep only one source selector/type mode.",
        "MutuallyExclusiveWhen central constraint.",
        '<variable name="x" source="data/entity/rows.ent.csv" type="row"/>',
        '<variable name="x" source="data/entity/rows.ent.csv" type="row" selector="all"/>',
        RuleSeverity.WARNING,
    ),
    _rule_definition(
        "DM211",
        RuleSeverity.ERROR,
        "Selector lacks resolvable count",
        "selector without a count is only cardinality-safe for a declared database client.",
        f"Add count bounds or use a declared database/mongodb source. {GUIDANCE_LOOKUP_POINTER}",
        "GenerateTask and VariableTask database selector contract.",
        '<generate name="g" source="db" selector="select *"/>',
        '<generate name="g" source="data/entity/rows.ent.csv" selector="all"/>',
    ),
    _rule_definition(
        "DM212",
        RuleSeverity.ERROR,
        "Invalid count expression",
        "count must be an integer literal or a supported script expression.",
        'Write digits, count="20", or a Python expression in braces, count="{2 + 1}"; an expression '
        'without braces is invalid. A braces count stops Build from deriving max_count: also set "max_count" to '
        "the rows of all products together (or 2000) at the top level of acceptance/build.json.",
        "ModelUtil count parser contract.",
        '<generate name="g" count="{2 + 1}"/>',
        '<generate name="g" count="1 if n == 1 else 0"/>',
        issue_code=IssueCode.PARSER_VALIDATION_FAILED,
    ),
    _rule_definition(
        "DM213",
        RuleSeverity.ERROR,
        "Unbounded nested cycle",
        "A cyclic nestedKey without count bounds cannot terminate.",
        "Add count, minCount or maxCount.",
        "NestedKey runtime length contract.",
        '<nestedKey name="x" type="list" source="data/entity/rows.ent.csv" cyclic="true" count="2"/>',
        '<nestedKey name="x" type="list" source="data/entity/rows.ent.csv" cyclic="true"/>',
    ),
    _rule_definition(
        "DM214",
        RuleSeverity.ERROR,
        "Missing companion attribute",
        "A declared companion attribute is present without the mode it requires.",
        "Add the required mode attribute or remove the companion.",
        "Central Requires constraints.",
        '<variable name="x" source="data/entity/rows.ent.csv" cyclic="true"/>',
        '<variable name="x" cyclic="true"/>',
        RuleSeverity.WARNING,
        issue_code=IssueCode.PARSER_VALIDATION_FAILED,
    ),
    _rule_definition(
        "DM216",
        RuleSeverity.WARNING,
        "Nested key has no data mode",
        "A nestedKey with children but no type, source or script expects a pre-existing field.",
        "Select list/dict, source or script unless template enrichment is intentional.",
        "NestedKey template-enrichment runtime branch.",
        '<nestedKey name="x" type="dict"><key name="a" constant="1"/></nestedKey>',
        '<nestedKey name="x"><key name="a" constant="1"/></nestedKey>',
    ),
    _rule_definition(
        "DM217",
        RuleSeverity.ERROR,
        "Incomplete attribute group",
        "An all-or-none attribute group is only partially configured.",
        "Provide the complete group or remove it.",
        "Central AllOrNone constraints.",
        '<generate name="g" start="2025-01-01" end="2025-01-02" interval="P1D"/>',
        '<generate name="g" start="2025-01-01"/>',
        RuleSeverity.WARNING,
    ),
    _rule_definition(
        "DM218",
        RuleSeverity.ERROR,
        "Forbidden attribute combination",
        "A central Forbids constraint is violated.",
        "Remove the forbidden companion or the gating attribute.",
        "Central Forbids constraints.",
        '<nestedKey name="x" script="{}"/>',
        '<nestedKey name="x" script="{}" type="dict"/>',
        RuleSeverity.WARNING,
        issue_code=IssueCode.PARSER_VALIDATION_FAILED,
    ),
    _rule_definition(
        "DM219",
        RuleSeverity.ERROR,
        "Invalid declared value",
        "A non-type attribute is outside its centrally declared valid values.",
        "Use one of the values exposed by the central constraint.",
        "Central ValidValues constraints.",
        '<variable name="x" constant="1" storage="value"/>',
        '<variable name="x" constant="1" storage="unknown"/>',
        RuleSeverity.WARNING,
    ),
    _rule_definition(
        "DM220",
        RuleSeverity.ERROR,
        "Invalid gated value",
        "An attribute value violates a centrally declared gated allowed-values rule.",
        "Use an allowed value for the active mode.",
        "Central AllowedValuesWhen constraints.",
        '<key name="x" type="string" outDateFormat="%Y"/>',
        '<key name="x" type="int" outDateFormat="%Y"/>',
        RuleSeverity.WARNING,
        issue_code=IssueCode.PARSER_VALIDATION_FAILED,
    ),
    _rule_definition(
        "DM221",
        RuleSeverity.ERROR,
        "Invalid conditional attributes",
        "A value-gated central constraint is violated.",
        "Use only attributes permitted by the selected mode.",
        "Central RequiresWhenValue and ForbidsWhenValue constraints.",
        '<array name="x" type="string" count="1"/>',
        '<array name="x" type="literal" count="1"/>',
        RuleSeverity.WARNING,
    ),
    _rule_definition(
        "DM301",
        RuleSeverity.WARNING,
        "Implicit random source order",
        "A source read without distribution uses random order, not source order.",
        "Set distribution explicitly to ordered or random.",
        "SourceDistribution default runtime contract.",
        '<variable name="x" source="data/entity/rows.ent.csv" distribution="ordered"/>',
        '<variable name="x" source="data/entity/rows.ent.csv"/>',
    ),
    _rule_definition(
        "DM302",
        RuleSeverity.HINT,
        "Source is fully materialized",
        "Non-ordered or unique source selection loads the complete source into memory.",
        "Use ordered for bounded paging or accept the memory cost explicitly.",
        "SourceDistribution.loads_all runtime contract.",
        '<variable name="x" source="data/entity/rows.ent.csv" distribution="ordered"/>',
        '<variable name="x" source="data/entity/rows.ent.csv" distribution="random"/>',
    ),
    _rule_definition(
        "DM303",
        RuleSeverity.HINT,
        "Unseeded run",
        "Without setup rngSeed, repeated executions intentionally differ.",
        "Add rngSeed when deterministic replay is required.",
        "Setup RNG lifecycle contract.",
        '<setup rngSeed="1"/>',
        "<setup/>",
    ),
    _rule_definition(
        "DM304",
        RuleSeverity.HINT,
        "Seed disables multiprocessing",
        "Seeded CE execution is serialized for deterministic replay.",
        "Remove multiprocessing settings or remove rngSeed according to the desired trade-off.",
        "Seeded GenerateTask execution contract.",
        '<setup rngSeed="1"><generate name="g" count="1"/></setup>',
        '<setup rngSeed="1"><generate name="g" count="1" numProcess="2"/></setup>',
    ),
    _rule_definition(
        "DM305",
        RuleSeverity.HINT,
        "Small page size",
        "A pageSize below 100 creates avoidable per-page overhead.",
        "Use pageSize at least 100 or omit it.",
        "Exporter and source paging behavior.",
        '<generate name="g" count="100" pageSize="100"/>',
        '<generate name="g" count="100" pageSize="10"/>',
    ),
    _rule_definition(
        "DM307",
        RuleSeverity.HINT,
        "Zero-count upsert",
        "A mongodb upsert target coerces count zero to one operation.",
        "Expect one upsert or remove the upsert target.",
        "MongoDB upsert runtime contract.",
        '<generate name="g" count="1" target="db.upsert"/>',
        '<generate name="g" count="0" target="db.upsert"/>',
    ),
    _rule_definition(
        "DM310",
        RuleSeverity.HINT,
        "Prefer native numeric range",
        "An eval-string IntegerGenerator duplicates the typed numeric range surface.",
        "Use type, min and max attributes.",
        "Native key range authoring contract.",
        '<key name="x" type="int" min="1" max="9"/>',
        '<key name="x" generator="IntegerGenerator(min=1,max=9)"/>',
    ),
    _rule_definition(
        "DM311",
        RuleSeverity.HINT,
        "Prefer native string bounds",
        "An eval-string StringGenerator duplicates native string length attributes.",
        "Use type=string with minLength/maxLength.",
        "Native key string-bound authoring contract.",
        '<key name="x" type="string" minLength="1" maxLength="9"/>',
        '<key name="x" generator="StringGenerator(min_len=1,max_len=9)"/>',
    ),
    _rule_definition(
        "DM314",
        RuleSeverity.ERROR,
        "Interpolation token in Python",
        "Double-underscore interpolation tokens are invalid inside Python expressions.",
        "Use the bare Python variable name in script, condition or where.",
        "Expression evaluator and string interpolation contracts.",
        '<key name="x" script="row.value"/>',
        '<key name="x" script="__row__.value"/>',
    ),
    _rule_definition(
        "DM321",
        RuleSeverity.WARNING,
        "Possible legacy language wrapper",
        "This executable attribute starts with a Benerator language wrapper that DATAMIMIC does not interpret.",
        "Translate scripts and conditions to Python; replace template selectors with a supported source selector. "
        "If this is an intentional Python dictionary, review and retain it.",
        "DATAMIMIC expression and source selector contracts.",
        '<key name="x" script="make_value()"/>',
        '<key name="x" script="{js:makeValue()}"/>',
    ),
    _rule_definition(
        "DM315",
        RuleSeverity.HINT,
        "Nested increment is local",
        "IncrementGenerator restarts per parent inside a nested generate and is a valid local sequence.",
        "Only when global uniqueness is required, compose the parent key with the local sequence.",
        "Generator lifecycle contract and nested-generate regression tests.",
        '<generate name="children" count="2"><key name="line_no" generator="IncrementGenerator"/>'
        '<key name="global_id" script="parent.id * 100 + this.line_no"/></generate>',
        '<generate name="children" count="2"><key name="global_id" generator="IncrementGenerator"/></generate>',
    ),
    _rule_definition(
        "DM316",
        RuleSeverity.HINT,
        "Source count may cap",
        "A non-cyclic source read can stop below count when its source is exhausted.",
        "Omit count to read the source once, or keep count at most the source size. "
        'For a file source, cyclic="True" also works; Build cannot prove a cyclic memstore readback.',
        "GenerateWorker StopIteration contract.",
        '<iterate name="x" source="data/entity/rows.ent.csv" distribution="ordered"/>',
        '<iterate name="x" source="data/entity/rows.ent.csv" count="99" distribution="ordered"/>',
    ),
    _rule_definition(
        "DM317",
        RuleSeverity.ERROR,
        "Nested numeric sequence will exhaust",
        "A finite positional numeric sequence has fewer values than the statically proven nested-scope demand.",
        "Increase the numeric range, reduce the nested cardinality, or use a non-finite per-row distribution.",
        "POSITIONAL_NUMBER_SEQUENCES and number_sequences StopIteration contract.",
        '<key name="n" type="int" min="1" max="16" distribution="step"/>',
        '<key name="n" type="int" min="1" max="2" distribution="step"/>',
    ),
    _rule_definition(
        "DM318",
        RuleSeverity.HINT,
        "Nested numeric sequence capacity is unproven",
        "A finite positional numeric sequence is in a dynamic nested scope, so exhaustion cannot be proven statically.",
        "Make parent and nested counts literal, or size the range for the maximum possible demand.",
        "POSITIONAL_NUMBER_SEQUENCES and dynamic generate cardinality contract.",
        '<generate name="p" count="2"><generate name="c" count="2">'
        '<key name="n" type="int" min="1" max="4" distribution="step"/></generate></generate>',
        '<generate name="p" source="data/entity/rows.ent.csv"><generate name="c" count="2">'
        '<key name="n" type="int" min="1" max="2" distribution="step"/></generate></generate>',
    ),
    _rule_definition(
        "DM319",
        RuleSeverity.WARNING,
        "Seeded script iterates a set",
        "Under rngSeed a script reads a set in an order-dependent way. The order of a set of strings follows the "
        "process hash seed, so two runs with the same rngSeed can differ.",
        "Use sorted(...), a list or a tuple; membership tests such as x in {...} stay safe.",
        "PYTHONHASHSEED set-iteration contract; Build replays every seeded model under three other hash seeds (#425).",
        '<setup rngSeed="1"><generate name="g" count="1">'
        "<key name=\"x\" script=\"sorted({'a', 'b'})[0]\"/></generate></setup>",
        '<setup rngSeed="1"><generate name="g" count="1">'
        "<key name=\"x\" script=\"list({'a', 'b'})[0]\"/></generate></setup>",
    ),
    _rule_definition(
        "DM320",
        RuleSeverity.WARNING,
        "Included step sets its own rngSeed",
        "The entry setup owns the seed of the run. An included step that sets rngSeed on its own setup is ignored: "
        "each step draws from a stream derived from the entry seed and the step path.",
        "Remove rngSeed from the step and set it on the entry setup, or change the entry seed to change the rows.",
        "Included step seed stream contract (#463); EE needs the same code (#472).",
        '<setup rngSeed="1"><include uri="model/10_step.xml"/></setup> with step <setup>',
        '<setup rngSeed="1"><include uri="model/10_step.xml"/></setup> with step <setup rngSeed="2">',
    ),
    _rule_definition(
        "DM401",
        RuleSeverity.ERROR,
        "Unknown target",
        "A target cannot be parsed or does not resolve to a built-in or declared client/memstore.",
        "Use a built-in target or declare the referenced id and operation.",
        "DSL target parser and ExportOperation enum.",
        '<generate name="g" count="1" target="JSON"/>',
        '<generate name="g" count="1" target="missing"/>',
    ),
    _rule_definition(
        "DM402",
        RuleSeverity.ERROR,
        "Unknown source",
        "A source is neither a supported data file nor a declared source id (error). A literal source file that is "
        "not in the project directory is a warning, because a run can write it first; otherwise the run stops with "
        "I101 at that source.",
        "Choose a source supported by this element. For a missing file, correct the path "
        "relative to the project directory or add the file there.",
        "Source routing contract; source file resolution against the project directory (#843).",
        '<variable name="x" source="data/entity/rows.ent.csv"/>',
        '<variable name="x" source="missing"/>',
        RuleSeverity.WARNING,
    ),
    _rule_definition(
        "DM403",
        RuleSeverity.WARNING,
        "Duplicate product name",
        "Sibling generate statements with the same name overwrite or merge captures.",
        "Give sibling products unique names.",
        "Product capture and exporter naming contract.",
        '<setup><generate name="a" count="1"/><generate name="b" count="1"/></setup>',
        '<setup><generate name="a" count="1"/><generate name="a" count="1"/></setup>',
    ),
    _rule_definition(
        "DM405",
        RuleSeverity.ERROR,
        "Missing include file",
        "A statically resolvable include path does not exist beside the descriptor.",
        "Fix the relative path or create the include file.",
        "Include parser path-resolution contract.",
        '<include uri="existing.properties"/>',
        '<include uri="missing.properties"/>',
        issue_code=IssueCode.INCLUDE_FILE_NOT_FOUND,
    ),
    _rule_definition(
        "DM409",
        RuleSeverity.ERROR,
        "Client and memstore share an id",
        "A <memstore> id equals a declared <database>/<mongodb> id; readers resolve the bare id as a "
        "memstore or as a client in different orders, so the same id reads different data. "
        "A client id equal to a built-in exporter name (CSV, JSON, ConsoleExporter) is refused too: a bare "
        "target names the exporter, so the client is never written and createTable creates no table.",
        "Rename the memstore or the client so each id names one thing.",
        "Source and target id resolution contract.",
        '<setup><database id="db" dbms="sqlite" url="sqlite:///a.db"/><memstore id="mem"/></setup>',
        '<setup><database id="x" dbms="sqlite" url="sqlite:///a.db"/><memstore id="x"/></setup>',
    ),
    _rule_definition(
        "DM410",
        RuleSeverity.WARNING,
        "Memstore source does not support selector",
        "A generate or iterate reading a memstore does not apply its selector to the rows. "
        "The selector can also prevent execution when it is used to infer the count.",
        "Remove selector or use a source that supports selectors. To read a subset, "
        "write that subset to a separate memstore entity or guard the downstream work with a row condition.",
        "Generate and iterate memstore source read contract.",
        '<generate name="g" source="mem" count="1"/>',
        '<generate name="g" source="mem" count="1" selector="select *"/>',
    ),
    _rule_definition(
        "DM407",
        RuleSeverity.WARNING,
        "Product has no delivery target",
        "When the document uses a file exporter and a product (root or nested child) "
        'has no usable target, its captured rows are not delivered. An empty target="" does not count. '
        "A nested child generate is not embedded in its parent's export. A document without a file exporter "
        "is an in-memory model and is not checked.",
        "Name a file or memstore exporter in target, or model the rows as a nestedKey list field of the "
        'parent. An empty target="" is the same as no target. This delivery rule must pass before Build '
        f"is ready. {GUIDANCE_LOOKUP_POINTER}",
        "DM JSON product targets, bounded Build policy and runtime export contract.",
        '<setup><generate name="customers" count="4" target="JSON"><key name="id" generator="IncrementGenerator"/>'
        '<generate name="accounts" count="2" target="JSON"><key name="customer_id" script="parent.id"/>'
        "</generate></generate></setup>",
        '<setup><generate name="customers" count="4" target="JSON"><key name="id" generator="IncrementGenerator"/>'
        '<generate name="accounts" count="2"><key name="customer_id" script="parent.id"/>'
        "</generate></generate></setup>",
        blocks_verification=True,
    ),
    _rule_definition(
        "DM408",
        RuleSeverity.WARNING,
        "CSV separator mismatches the project file",
        "The configured CSV separator yields one column per sampled row, but another common delimiter splits the same "
        "sample into consistent multi-column rows. The file is probably pipe- or semicolon-delimited while the "
        "descriptor declares comma, or the descriptor inherited the wrong default separator.",
        "Remove the separator/defaultSeparator override for a pipe-delimited project .ent.csv file, or rewrite the "
        "file with the declared delimiter. Keep the declaration only when the file really uses that delimiter.",
        "CSV source separator contract and project .ent.csv pipe convention (#694).",
        '<generate name="rows" source="data/entity/rows.ent.csv" count="1"/>',
        '<setup defaultSeparator=","><generate name="rows" source="data/entity/rows.ent.csv" count="1"/></setup>',
    ),
)

_AUTHORING_RULE_DEFINITIONS_BY_ID = {definition.id: definition for definition in _AUTHORING_RULE_DEFINITIONS}
if len(_AUTHORING_RULE_DEFINITIONS_BY_ID) != len(_AUTHORING_RULE_DEFINITIONS):
    raise ValueError("duplicate authoring rule ids in central catalog")
AUTHORING_RULE_DEFINITIONS: Mapping[str, RuleDefinition] = MappingProxyType(_AUTHORING_RULE_DEFINITIONS_BY_ID)
CSV_SEPARATOR_MISMATCH = AUTHORING_RULE_DEFINITIONS["DM408"]


def authoring_rule_definitions() -> tuple[RuleDefinition, ...]:
    """All public authoring rules in stable ID order."""
    return tuple(sorted(AUTHORING_RULE_DEFINITIONS.values(), key=lambda definition: definition.id))


def authoring_rule_definition(rule_id: str) -> RuleDefinition:
    """Resolve one public authoring rule by stable ID."""
    return AUTHORING_RULE_DEFINITIONS[rule_id]


def serialize_rule_definition(definition: RuleDefinition) -> dict[str, str | bool]:
    """Project one catalog entry to CLI/MCP-friendly plain data."""
    serialized: dict[str, str | bool] = {
        "id": definition.id,
        "severity": definition.severity.value,
        "title": definition.title,
        "explanation": definition.explanation,
        "fix_hint": definition.fix_hint,
        "provenance": definition.provenance,
        "valid_example": definition.valid_example,
        "invalid_example": definition.invalid_example,
        "docs": definition.docs,
    }
    if definition.advisory_severity is not None:
        serialized["advisory_severity"] = definition.advisory_severity.value
    if definition.blocks_verification:
        serialized["blocks_verification"] = True
    return serialized
