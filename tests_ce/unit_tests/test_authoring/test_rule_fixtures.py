# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Fixture-driven lint regression: every fixture descriptor seeds known violations;
the linter must report (at least) exactly those rule ids. Doubles as the eval set."""

from pathlib import Path

import pytest

from datamimic_ce.authoring.adapters.linter import lint_descriptor

_FIXTURES = Path(__file__).resolve().parent / "fixtures"

# fixture -> rule ids that MUST be reported (subset match: broad hints like DM303 may add to it)
EXPECTED: dict[str, set[str]] = {
    "fx_xml_syntax.xml": {"DM001"},
    "fx_unknown_element.xml": {"DM101"},
    "fx_bad_nesting.xml": {"DM102", "DM107"},
    "fx_typo_attribute.xml": {"DM103"},
    "fx_missing_required.xml": {"DM104"},
    "fx_bad_enum.xml": {"DM105"},
    "fx_root_not_setup.xml": {"DM106"},
    "fx_dead_attr.xml": {"DM103"},  # bucket was purged EE surface -> unknown attribute
    "fx_count_conflicts.xml": {"DM201", "DM212"},
    "fx_missing_count.xml": {"DM202"},
    "fx_key_two_modes.xml": {"DM203"},
    "fx_unique_misuse.xml": {"DM204"},
    "fx_source_modes.xml": {"DM205", "DM214"},
    "fx_nestedkey_cyclic.xml": {"DM213"},
    "fx_memory_and_seed.xml": {"DM301", "DM302", "DM303"},
    "fx_seed_multiprocess_pagesize.xml": {"DM304", "DM305"},
    "fx_upsert_zero.xml": {"DM307"},
    "fx_generator_strings.xml": {"DM310", "DM311"},
    "fx_undeclared_refs.xml": {"DM401", "DM403"},
    "fx_engine_fallback.xml": {"DM000"},
    "fx_script_interpolation.xml": {"DM314"},
    "fx_nestedkey_no_type.xml": {"DM216"},
    "fx_unknown_source.xml": {"DM402"},
    "fx_missing_include.xml": {"DM405"},
    "fx_selector_without_count.xml": {"DM211"},
    "fx_key_type_list.xml": {"DM105"},  # C-2 regression: key type=list is invalid
    "fx_variable_two_modes.xml": {"DM203"},  # C-3: variable with two modes is invalid
    "fx_iteration_selector_no_source.xml": {"DM214"},  # C-1: iterationSelector requires source
}


@pytest.mark.parametrize("fixture", sorted(EXPECTED))
def test_fixture_reports_seeded_rules(fixture: str) -> None:
    result = lint_descriptor(_FIXTURES / fixture)
    found = {diag.rule for diag in result.diagnostics}
    missing = EXPECTED[fixture] - found
    assert not missing, f"{fixture}: expected {missing} in {sorted(found)}"


@pytest.mark.parametrize(
    ("attributes", "expected"),
    [
        ("", {"DM301", "DM316"}),
        ('unique="true"', {"DM301", "DM302", "DM316"}),
        ('distribution="ordered"', {"DM316"}),
        ('distribution="ordered" unique="true"', {"DM302", "DM316"}),
        ('distribution="random"', {"DM302", "DM316"}),
        ('distribution="cumulated"', {"DM302"}),
        ('distribution=""', {"DM105", "DM316"}),
        ('distribution="unknown"', {"DM105", "DM316"}),
        ('distribution="unknown" unique="true"', {"DM105", "DM302", "DM316"}),
    ],
)
def test_source_distribution_advice(attributes: str, expected: set[str]) -> None:
    from datamimic_ce.authoring.adapters.linter import lint_source

    xml = f'<setup rngSeed="1"><generate name="g" source="rows.csv" count="2" {attributes}/></setup>'
    rules = {d.rule for d in lint_source(xml).diagnostics}
    assert rules & {"DM105", "DM301", "DM302", "DM316"} == expected


@pytest.mark.parametrize(
    ("raw", "attributes", "warns"),
    [
        ("", "", True),
        ("unknown", "", True),
        ("unknown", 'cyclic="true"', False),
        ("unknown", 'cyclic="false"', True),
        ("unknown", 'weightColumn=""', False),
        ("unknown", 'weightColumn="w"', False),
    ],
)
def test_invalid_distribution_diagnostics(raw: str, attributes: str, warns: bool) -> None:
    """Keep the diagnostics from 5c193035 even when the distribution is unknown."""
    from datamimic_ce.authoring.adapters.linter import lint_source

    xml = (
        f'<setup rngSeed="1"><generate name="g" source="rows.csv" count="2" distribution="{raw}" {attributes}/></setup>'
    )
    expected = [
        (
            "DM105",
            "/setup/generate",
            "An attribute value is outside the vocabulary derived for its element context. "
            f"Evidence: distribution='{raw}' on <generate>",
        )
    ]
    if warns:
        expected.append(
            (
                "DM316",
                "/setup/generate",
                "A non-cyclic source read can stop below count when its source is exhausted. "
                'Evidence: count="2", source="rows.csv"',
            )
        )
    assert [(d.rule, d.path, d.message) for d in lint_source(xml).diagnostics] == expected


def test_dm401_validates_client_operation() -> None:
    from datamimic_ce.authoring.adapters.linter import lint_source

    def _op_flagged(op: str) -> bool:
        xml = (
            f'<setup rngSeed="1"><mongodb id="db"/>'
            f'<generate name="g" count="3" source="db" selector="find: \'c\', filter: {{}}" '
            f'target="db.{op}"/></setup>'
        )
        return any(d.rule == "DM401" for d in lint_source(xml).diagnostics)

    assert not any(_op_flagged(op) for op in ("update", "upsert", "delete"))  # real ops (#165)
    assert _op_flagged("insert") and _op_flagged("frobnicate")  # typos / unsupported


def test_dm315_increment_generator_fires_nested_only() -> None:
    from datamimic_ce.authoring.adapters.linter import lint_source

    nested = (
        '<setup rngSeed="1"><generate name="parents" count="5" target="ConsoleExporter">'
        '<key name="pid" generator="IncrementGenerator"/>'
        '<generate name="children" count="3" target="ConsoleExporter">'
        '<key name="cid" generator="IncrementGenerator()"/>'
        "</generate></generate></setup>"
    )
    diags = [d for d in lint_source(nested).diagnostics if d.rule == "DM315"]
    # nested cid fires; top-level pid stays silent
    assert [d.name for d in diags] == ["cid"]
    assert "parent" in diags[0].fix_hint and "this." in diags[0].fix_hint

    # keys inside <nestedKey> are per-record list items, not per-parent id sequences
    nested_key = (
        '<setup rngSeed="1"><generate name="g" count="5" target="ConsoleExporter">'
        '<key name="id" generator="IncrementGenerator"/>'
        '<nestedKey name="items" type="list" count="2">'
        '<key name="seq" generator="IncrementGenerator"/></nestedKey>'
        "</generate></setup>"
    )
    assert not [d for d in lint_source(nested_key).diagnostics if d.rule == "DM315"]


def test_dm310_dm311_hint_the_key_but_not_the_variable() -> None:
    from datamimic_ce.authoring.adapters.linter import lint_source

    # Why: the hint says "use type= min= max=", and a <variable> refuses that form (DM214).
    xml = (
        '<setup rngSeed="1"><generate name="g" count="1" target="ConsoleExporter">'
        '<variable name="v" generator="IntegerGenerator(min=1, max=9)"/>'
        '<variable name="w" generator="StringGenerator(max_len=5)"/>'
        '<key name="k" generator="IntegerGenerator(min=1, max=9)"/>'
        '<key name="s" generator="StringGenerator(max_len=5)"/>'
        "</generate></setup>"
    )
    hinted = {(d.rule, d.name) for d in lint_source(xml).diagnostics if d.rule in {"DM310", "DM311"}}
    assert hinted == {("DM310", "k"), ("DM311", "s")}


def test_dm316_count_with_source_hints_the_silent_cap() -> None:
    from datamimic_ce.authoring.adapters.linter import lint_source

    base = (
        '<setup rngSeed="1"><memstore id="mem"/>'
        '<generate name="seed" count="5" target="mem"><key name="x" constant="1"/></generate>'
        '<iterate name="reader" source="mem" type="seed" distribution="ordered" '
        'count="99" {extra}target="ConsoleExporter"/></setup>'
    )
    fired = lint_source(base.format(extra="")).diagnostics
    assert any(d.rule == "DM316" and d.name == "reader" for d in fired)
    # cyclic wraps the source — no silent cap, no hint
    silent = lint_source(base.format(extra='cyclic="True" ')).diagnostics
    assert not any(d.rule == "DM316" for d in silent)
    # {script} counts are not literal digits — out of scope
    scripted = lint_source(base.format(extra="").replace('count="99"', 'count="{5 * 3}"')).diagnostics
    assert not any(d.rule == "DM316" for d in scripted)


@pytest.mark.parametrize(
    ("count", "producer", "fires"),
    [
        pytest.param("4", 'name="seed" count="5"', False, id="below-producer-size"),
        pytest.param("5", 'name="seed" count="5"', False, id="equal-to-producer-size"),
        pytest.param("6", 'name="seed" count="5"', True, id="above-producer-size"),
        pytest.param("5", 'name="other" targetEntity="seed" count="5"', False, id="producer-by-target-entity"),
        pytest.param("5", 'name="seed" count="{5}"', True, id="script-producer-count-is-unknown"),
        pytest.param("5", 'name="unrelated" count="5"', True, id="no-producer-of-the-entity"),
    ],
)
def test_dm316_is_silent_when_count_is_within_the_proven_memstore_size(count: str, producer: str, fires: bool) -> None:
    """#355 item 7: a readback of exactly the producer size cannot stop below its count."""
    from datamimic_ce.authoring.adapters.linter import lint_source

    xml = (
        f'<setup rngSeed="1"><memstore id="mem"/><generate {producer} target="mem"><key name="x" constant="1"/>'
        f'</generate><generate name="reader" source="mem" sourceEntity="seed" count="{count}">'
        '<key name="y" script="this.x"/></generate></setup>'
    )
    assert any(d.rule == "DM316" for d in lint_source(xml).diagnostics) is fires


_PRODUCER = '<generate name="seed" count="5" target="mem"><key name="x" constant="1"/></generate>'
_SOURCE_PRODUCER = (
    '<generate name="seed" source="rows.csv" count="5" target="mem"><key name="x" constant="1"/></generate>'
)
_READER = (
    '<generate name="reader" source="mem" sourceEntity="seed" count="5"><key name="y" script="this.x"/></generate>'
)


@pytest.mark.parametrize(
    ("steps", "fires"),
    [
        pytest.param(_PRODUCER + _READER, False, id="readback-after-literal-producer"),
        pytest.param(_PRODUCER.replace('"mem"', '"mem()"') + _READER, False, id="empty-call"),
        pytest.param(_PRODUCER.replace('"mem"', '"mem.update"') + _READER, True, id="operation-is-not-a-writer"),
        pytest.param(_READER + _PRODUCER, True, id="readback-before-its-producer-reads-an-empty-store"),
        pytest.param(_SOURCE_PRODUCER + _READER, True, id="source-producer-can-stop-below-its-count"),
    ],
)
def test_dm316_trusts_only_a_literal_producer_that_runs_first(steps: str, fires: bool) -> None:
    from datamimic_ce.authoring.adapters.linter import lint_source

    diagnostics = lint_source(f'<setup rngSeed="1"><memstore id="mem"/>{steps}</setup>').diagnostics
    assert any(d.rule == "DM316" and d.name == "reader" for d in diagnostics) is fires


def test_db_descriptor_lints_without_spurious_credential_error() -> None:
    from datamimic_ce.authoring.adapters.linter import lint_source

    # A <variable source= selector=> reading a declared client is valid DSL; the linter
    # must NOT reject it just because DB credentials aren't wired in the lint environment.
    ok = (
        '<setup rngSeed="1"><mongodb id="mongodb"/>'
        '<generate name="g" count="5" distribution="ordered" target="ConsoleExporter">'
        '<variable name="mongo_data" source="mongodb" selector="find: \'c\', filter: {}"/>'
        '<key name="v" script="mongo_data.x"/></generate></setup>'
    )
    result = lint_source(ok)
    assert result.ok, [(d.rule, d.message) for d in result.diagnostics]
    assert not any(d.rule == "DM000" for d in result.diagnostics)

    # but a real structural error in a DB descriptor is still caught by phase 2
    broken = (
        '<setup rngSeed="1"><mongodb id="m"/>'
        '<generate name="g" count="1" target="ConsoleExporter"><key name="x" bogus="1"/></generate></setup>'
    )
    assert not lint_source(broken).ok

    # a MISSING STRUCTURAL attr (<database> without dbms) shares the credential
    # message but must NOT be suppressed — it is a real error, not an env concern.
    missing_dbms = (
        '<setup rngSeed="1"><database id="db" system="mongodb"/>'
        '<generate name="g" count="1" source="db" selector="find: \'c\', filter: {}" '
        'target="ConsoleExporter"/></setup>'
    )
    assert not lint_source(missing_dbms).ok


def test_dm105_distribution_is_context_aware() -> None:
    """distribution= means NumberDistribution on <key>/<id> (numeric-range sequence) but
    SourceDistribution everywhere else (row selection) — DM105 must validate against the
    right enum instead of always assuming SourceDistribution."""
    from datamimic_ce.authoring.adapters.linter import lint_source

    # valid numeric-range sequence value, invalid as a SourceDistribution -- must NOT fire
    numeric = lint_source(
        '<setup rngSeed="1"><generate name="g" count="5" target="ConsoleExporter">'
        '<key name="n" type="int" min="0" max="100" distribution="step"/></generate></setup>'
    )
    assert not any(d.rule == "DM105" for d in numeric.diagnostics), numeric.diagnostics

    # valid SourceDistribution value, invalid as a NumberDistribution -- must fire on <key>
    bad_numeric = lint_source(
        '<setup rngSeed="1"><generate name="g" count="5" target="ConsoleExporter">'
        '<key name="n" type="int" min="0" max="100" distribution="random"/></generate></setup>'
    )
    assert any(d.rule == "DM105" for d in bad_numeric.diagnostics)

    # unchanged: <variable>/<generate> still validate against SourceDistribution
    source_ctx = lint_source(
        '<setup rngSeed="1"><generate name="g" count="5" target="ConsoleExporter">'
        '<variable name="p" entity="Person" distribution="step"/>'
        '<key name="n" script="p.name"/></generate></setup>'
    )
    assert any(d.rule == "DM105" for d in source_ctx.diagnostics)


def test_dm105_type_hint_points_to_datetime_construct() -> None:
    from datamimic_ce.authoring.adapters.linter import lint_source

    result = lint_source(
        '<setup rngSeed="1"><generate name="g" count="5" target="ConsoleExporter">'
        '<key name="at" type="datetime"/></generate></setup>'
    )
    diag = next(d for d in result.diagnostics if d.rule == "DM105")
    assert "DateTimeGenerator" in diag.fix_hint
    assert "ts.now" in diag.fix_hint


def test_dm105_skips_scalar_type_check_on_source_backed_read() -> None:
    """On <variable>/<nestedKey> with source=, type= selects the producing statement's
    name (StatementUtil.resolve_source_entity: sourceEntity -> type -> name) -- an
    arbitrary id, not a scalar cast. Must not be checked against the scalar type list."""
    from datamimic_ce.authoring.adapters.linter import lint_source

    memstore_read = lint_source(
        '<setup rngSeed="1"><memstore id="mem"/>'
        '<generate name="orders" count="5" target="mem">'
        '<key name="n" type="int"/></generate>'
        '<generate name="summary" count="5">'
        '<variable name="row" source="mem" type="orders" distribution="ordered"/>'
        '<key name="n" script="row.n"/></generate></setup>'
    )
    assert not any(d.rule == "DM105" for d in memstore_read.diagnostics), memstore_read.diagnostics

    # unchanged: same tag, no source= -- type= is still a scalar cast and still checked
    no_source = lint_source(
        '<setup rngSeed="1"><generate name="g" count="5" target="ConsoleExporter">'
        '<variable name="p" type="bogus" constant="x"/>'
        '<key name="n" script="p"/></generate></setup>'
    )
    assert any(d.rule == "DM105" for d in no_source.diagnostics)

    # unchanged: <key>/<id> never read a source (key_task.py ignores it) -- always checked
    key_bogus = lint_source(
        '<setup rngSeed="1"><generate name="g" count="5" target="ConsoleExporter">'
        '<key name="n" type="bogus"/></generate></setup>'
    )
    assert any(d.rule == "DM105" for d in key_bogus.diagnostics)


def test_dm401_dm402_hints_show_the_memstore_declaration() -> None:
    """A missing target/source id is fixed by declaring a <memstore> -- show the literal
    snippet instead of just naming the concept, so a weak model can copy it mechanically."""
    from datamimic_ce.authoring.adapters.linter import lint_source

    dm401 = lint_source(
        '<setup rngSeed="1"><generate name="g" count="5" target="mem"><key name="n" type="int"/></generate></setup>'
    )
    diag = next(d for d in dm401.diagnostics if d.rule == "DM401")
    assert '<memstore id="mem"/>' in diag.fix_hint

    dm402 = lint_source(
        '<setup rngSeed="1"><generate name="g" source="mem" count="5" '
        'target="ConsoleExporter"><key name="n" constant="1"/></generate></setup>'
    )
    diag = next(d for d in dm402.diagnostics if d.rule == "DM402")
    assert '<memstore id="mem"/>' in diag.fix_hint


_DB = '<database id="{id}" dbms="sqlite" url="sqlite:///a.db"/>'
_MONGO = '<mongodb id="{id}"/>'
_MEM = '<memstore id="{id}"/>'


@pytest.mark.parametrize(
    ("declarations", "fires"),
    [
        pytest.param(_DB.format(id="x") + _MEM.format(id="x"), True, id="database-and-memstore-share-id"),
        pytest.param(_MEM.format(id="x") + _DB.format(id="x"), True, id="memstore-declared-first"),
        pytest.param(_MONGO.format(id="x") + _MEM.format(id="x"), True, id="mongodb-and-memstore-share-id"),
        pytest.param(_MEM.format(id="x") + _MEM.format(id="x"), False, id="two-memstores-same-id-not-this-rule"),
        pytest.param(_DB.format(id="db") + _MEM.format(id="mem"), False, id="distinct-ids"),
        pytest.param(_MEM.format(id="x"), False, id="memstore-only"),
    ],
)
def test_dm409_rejects_one_id_declared_as_client_and_memstore(declarations: str, fires: bool) -> None:
    """#712: generate and variable resolve a bare id in opposite orders, so lint refuses the shared id."""
    from datamimic_ce.authoring.adapters.linter import lint_source

    xml = (
        f'<setup rngSeed="1">{declarations}<generate name="g" count="1" target="ConsoleExporter">'
        '<key name="k" constant="1"/></generate></setup>'
    )
    found = [d for d in lint_source(xml).diagnostics if d.rule == "DM409"]
    assert bool(found) is fires
    if fires:
        assert 'id="x"' in found[0].message and "Rename" in found[0].fix_hint


@pytest.mark.parametrize(
    ("declaration", "fires"),
    [
        pytest.param(_DB.format(id="CSV"), True, id="database-named-like-buffered-exporter"),
        pytest.param(_MONGO.format(id="JSON"), True, id="mongodb-named-like-buffered-exporter"),
        pytest.param(_DB.format(id="ConsoleExporter"), True, id="database-named-like-diagnostic-exporter"),
        pytest.param(_DB.format(id="csv"), False, id="lowercase-name-is-not-an-exporter"),
        pytest.param(_DB.format(id="CSVdb"), False, id="distinct-name"),
    ],
)
def test_dm409_rejects_client_id_equal_to_builtin_exporter(declaration: str, fires: bool) -> None:
    """#730: a bare target resolves a built-in exporter before a client, so createTable on that client made no table."""
    from datamimic_ce.authoring.adapters.linter import lint_source

    xml = (
        f'<setup rngSeed="1">{declaration}<generate name="g" count="1"><key name="k" constant="1"/></generate></setup>'
    )
    found = [d for d in lint_source(xml).diagnostics if d.rule == "DM409"]
    assert bool(found) is fires
    if fires:
        assert "exporter" in found[0].message and "Rename" in found[0].fix_hint


def test_dm401_uses_adapter_exporter_names_and_reports_parse_errors() -> None:
    from datamimic_ce.authoring.adapters.linter import lint_source
    from datamimic_ce.engine.io.api import buffered_exporter_names

    buffered_names = buffered_exporter_names()
    valid_targets = ", ".join(sorted(buffered_names))
    valid = lint_source(f'<setup rngSeed="1"><generate name="g" count="1" target="{valid_targets}"/></setup>')
    assert not [diagnostic for diagnostic in valid.diagnostics if diagnostic.rule == "DM401"]

    invalid = lint_source('<setup rngSeed="1"><generate name="g" count="1" target="unknown_target"/></setup>')
    diag = next(diagnostic for diagnostic in invalid.diagnostics if diagnostic.rule == "DM401")
    assert "known targets:" in diag.fix_hint
    assert all(name in diag.fix_hint for name in buffered_names)
    assert "ConsoleExporter" in diag.fix_hint

    malformed = lint_source('<setup rngSeed="1"><generate name="g" count="1" target="CSV(chunk_size=)"/></setup>')
    malformed_diag = next(diagnostic for diagnostic in malformed.diagnostics if diagnostic.rule == "DM401")
    assert "target parser returned: Error parsing function string: " in malformed_diag.message


@pytest.mark.parametrize("target", ("123", "True", "None"))
def test_dm401_rejects_non_string_target_constants_without_crashing(target: str) -> None:
    from datamimic_ce.authoring.adapters.linter import lint_source

    result = lint_source(f'<setup rngSeed="1"><generate name="g" count="1" target="{target}"/></setup>')
    assert any(diagnostic.rule == "DM401" for diagnostic in result.diagnostics)


def test_dry_run_never_crashes_on_parse_error() -> None:
    from datamimic_ce.authoring.adapters.bounded_executor import CeBoundedExecutor
    from datamimic_ce.authoring.domain.requests import BoundedExecutionRequest

    # A descriptor whose engine re-parse raises must yield a diagnostic, not crash the tool.
    result = CeBoundedExecutor().execute(
        BoundedExecutionRequest(
            xml='<setup rngSeed="1"><database id="db" system="mongodb"/>'
            '<generate name="g" count="1" source="db" selector="find: \'c\', filter: {}" '
            'target="ConsoleExporter"/></setup>'
        )
    )
    assert not result.ok and result.diagnostics


def test_clean_descriptor_is_ok() -> None:
    result = lint_descriptor(_FIXTURES / "fx_clean.xml")
    errors = [d for d in result.diagnostics if d.severity.value == "error"]
    assert result.ok and not errors, [d.message for d in result.diagnostics]


def test_typo_fix_hint_carries_did_you_mean() -> None:
    result = lint_descriptor(_FIXTURES / "fx_typo_attribute.xml")
    typo = next(d for d in result.diagnostics if d.rule == "DM103")
    assert "pageSize" in typo.fix_hint


def test_diagnostics_carry_location_and_hint() -> None:
    result = lint_descriptor(_FIXTURES / "fx_typo_attribute.xml")
    for diag in result.diagnostics:
        assert diag.fix_hint, f"{diag.rule} without fix_hint"
        assert diag.path.startswith("/"), diag
        assert diag.line is None or diag.line >= 1


@pytest.mark.parametrize("tag", ["generate", "iterate"])
@pytest.mark.parametrize("count", ["", ' count="1"'])
def test_memstore_selector_advisory_only_for_declared_memory_source(tag: str, count: str) -> None:
    from datamimic_ce.authoring.adapters.linter import lint_source

    xml = (
        '<setup rngSeed="1"><memstore id="mem"/>'
        '<database id="db" dbms="sqlite" url="sqlite:///a.db"/>'
        f'<{tag} name="memory" source="mem"{count} selector="SECRET_SELECTOR"/>'
        f'<{tag} name="sql" source="db" count="1" selector="SELECT * FROM rows"/>'
        f'<{tag} name="dynamic" source="{{store}}" count="1" selector="x"/>'
        f'<{tag} name="empty" source="mem" count="1" selector=""/>'
        "</setup>"
    )
    findings = [d for d in lint_source(xml).diagnostics if d.rule == "DM410"]
    assert len(findings) == 1
    assert findings[0].name == "memory"
    assert findings[0].severity.value == "warning"
    assert findings[0].location.attribute == "selector"
    assert "SECRET_SELECTOR" not in str(findings[0])


@pytest.mark.parametrize(
    ("yes", "on", "expected"),
    [
        ("yes", "on", {"DM302", "DM304", "DM213"}),
        ("True", "1", {"DM302", "DM304", "DM213"}),
        ("no", "off", {"DM316", "DM410"}),
        ("False", "0", {"DM316", "DM410"}),
    ],
)
def test_boolean_spellings_gate_advice_like_the_dsl(yes: str, on: str, expected: set[str]) -> None:
    from datamimic_ce.authoring.adapters.linter import lint_source

    xml = (_FIXTURES / "fx_boolean_attributes.xml").read_text(encoding="utf-8")
    xml = xml.replace('"yes"', f'"{yes}"').replace('"on"', f'"{on}"')
    findings = {
        d.rule
        for d in lint_source(xml).diagnostics
        if d.rule in {"DM213", "DM302", "DM304", "DM410"} or (d.rule == "DM316" and d.name == "wrapped")
    }
    assert findings == expected


def test_weighted_draws_do_not_recommend_ordering_or_warn_about_exhaustion():
    from datamimic_ce.authoring.adapters.linter import lint_source

    xml = '<setup><generate name="r" source="rows.wgt.ent.csv" weightColumn="w" count="100"/></setup>'
    assert not {d.rule for d in lint_source(xml).diagnostics} & {"DM301", "DM302", "DM316"}
