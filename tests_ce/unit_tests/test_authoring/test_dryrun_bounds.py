# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Hard bounds, runtime evidence, and process cancellation for authoring dry-runs."""

import time
from pathlib import Path

import pytest

import datamimic_ce.authoring.adapters.dryrun as dryrun_module
from datamimic_ce.authoring.adapters.bounded_executor import CeBoundedExecutor
from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext
from datamimic_ce.authoring.domain.capture import CaptureStatus
from datamimic_ce.authoring.domain.diagnostics import AuthoringSystemDiagnosticCode
from datamimic_ce.authoring.domain.requests import BoundedExecutionRequest


def _execute_source(xml, **kwargs):
    return CeBoundedExecutor().execute(BoundedExecutionRequest(xml=xml, **kwargs))


def _execute_file(path, **kwargs):
    return CeBoundedExecutor(AuthoringWorkspaceContext(path.parent)).execute(
        BoundedExecutionRequest(xml=path.read_text(encoding="utf-8"), **kwargs)
    )


def test_nested_generate_capture_uses_one_global_limit() -> None:
    xml = """<setup rngSeed="1">
        <generate name="parents" count="1" target="ConsoleExporter">
            <key name="parent_id" generator="IncrementGenerator"/>
            <generate name="children" count="3" target="ConsoleExporter">
                <key name="local_seq" generator="IncrementGenerator"/>
            </generate>
        </generate>
    </setup>"""

    result = _execute_source(xml, max_count=4)

    assert result.ok
    products = {product.name: product for product in result.captured.products}
    child = products["children"]
    assert len(child.rows) == 3
    assert child.capture.status is CaptureStatus.COMPLETE
    assert child.capture.complete
    assert child.capture.requested == 3
    assert child.capture.observed == 3
    assert child.capture.limit == 4


def test_time_series_capture_reports_the_global_limit() -> None:
    xml = (
        '<setup rngSeed="1"><generate name="rows" start="2026-01-01T00:00:00" '
        'end="2026-01-01T03:00:00" interval="PT1H" count="1">'
        '<key name="timestamp" script="ts.now"/></generate></setup>'
    )

    result = _execute_source(xml, max_count=5)

    assert result.ok, result.diagnostics
    product = result.captured.products[0]
    assert len(product.rows) == 3
    assert product.capture.limit == 5


@pytest.mark.parametrize("max_count", [4, 10])
def test_finite_file_source_reports_proven_exhaustion(tmp_path: Path, max_count: int) -> None:
    (tmp_path / "rows.csv").write_text("id|name\n1|A\n2|B\n3|C\n", encoding="utf-8")
    descriptor = tmp_path / "datamimic.xml"
    descriptor.write_text(
        '<setup rngSeed="1"><generate name="rows" source="rows.csv" '
        'distribution="ordered" target="ConsoleExporter"/></setup>',
        encoding="utf-8",
    )

    result = _execute_file(descriptor, max_count=max_count)

    assert result.ok
    product = result.captured.products[0]
    assert len(product.rows) == 3
    assert product.capture.status is CaptureStatus.EXHAUSTED
    assert product.capture.complete
    assert product.capture.requested == product.capture.observed == 3
    assert product.capture.limit == max_count


def test_finite_file_source_at_limit_is_noncomplete(tmp_path: Path) -> None:
    (tmp_path / "rows.csv").write_text("id\n1\n2\n3\n", encoding="utf-8")
    descriptor = tmp_path / "datamimic.xml"
    descriptor.write_text(
        '<setup rngSeed="1"><generate name="rows" source="rows.csv" '
        'distribution="ordered" target="ConsoleExporter"/></setup>',
        encoding="utf-8",
    )

    product = _execute_file(descriptor, max_count=1).captured.products[0]

    assert len(product.rows) == 1
    assert product.capture.status is CaptureStatus.CAPPED
    assert not product.capture.complete
    assert product.capture.requested == 3
    assert product.capture.observed == product.capture.limit == 1


def test_missing_file_measurement_cannot_prove_exhaustion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from datamimic_ce.engine.dsl.api import DescriptorParser
    from datamimic_ce.engine.io.api import load_connection_profile

    descriptor = tmp_path / "model.xml"
    descriptor.write_text('<setup><generate name="rows" source="rows.csv" distribution="ordered"/></setup>')
    root = DescriptorParser.parse(descriptor, None, "production", profile_loader=load_connection_profile)
    states, budgets, statements = {}, {}, {}

    def unexpected_read(*args, **kwargs):
        pytest.fail("Authoring must not perform an independent source count")

    monkeypatch.setattr("datamimic_ce.engine.io.api.count_source", unexpected_read)
    dryrun_module.neutralize_for_dry_run(
        root,
        max_count=3,
        allow_side_effects=False,
        generations=states,
        product_budgets=budgets,
        bounded_statements=statements,
        descriptor_dir=tmp_path,
    )
    stmt = statements["rows"]
    assert stmt.count is None
    assert states[stmt].use_limit
    dryrun_module._check_runtime_counts(budgets, statements, states, {"rows": ({"id": 1},)})
    proof = dryrun_module._capture_evidence(budgets["rows"], observed=1, max_count=3, observed_by_name={})
    assert proof.status is CaptureStatus.UNKNOWN


@pytest.mark.parametrize(
    ("selection", "status"),
    [("""where="keep == 'yes'" """, CaptureStatus.UNKNOWN), ('offset="2"', CaptureStatus.EXHAUSTED)],
)
def test_file_exhaustion_uses_the_runtime_window(tmp_path: Path, selection: str, status: CaptureStatus) -> None:
    (tmp_path / "rows.csv").write_text("id|keep\n1|no\n2|no\n3|yes\n4|yes\n")
    descriptor = tmp_path / "model.xml"
    descriptor.write_text(
        f'<setup><generate name="rows" source="rows.csv" distribution="ordered" count="4" {selection}/></setup>'
    )
    result = _execute_file(descriptor, max_count=5)
    assert result.ok, result.diagnostics
    (product,) = result.captured.products
    assert [row["id"] for row in product.rows] == ["3", "4"]
    assert product.capture.requested == 4
    assert product.capture.status is status


@pytest.mark.parametrize(("limit", "status"), [(7, CaptureStatus.CAPPED), (8, CaptureStatus.COMPLETE)])
def test_minimum_only_range_uses_runtime_upper_bound(limit, status) -> None:
    xml = """<setup rngSeed="1">
        <generate name="r" minCount="3"><key name="x" constant="1"/></generate>
    </setup>"""

    result = _execute_source(xml, max_count=limit)

    assert result.ok
    (product,) = result.captured.products
    assert product.capture.status is status
    assert product.capture.limit == limit
    assert len(product.rows) == 7


def test_ranged_counts_are_bounded() -> None:
    # Dynamic counts are evaluated and refused above the limit instead (test_dynamic_count_bounded.py).
    xml = """<setup rngSeed="1">
        <generate name="range" minCount="100" maxCount="200"><key name="x" constant="1"/></generate>
    </setup>"""

    result = _execute_source(xml, max_count=2)

    assert result.ok
    assert {product.name: len(product.rows) for product in result.captured.products} == {"range": 2}
    assert result.captured.products[0].capture.status is CaptureStatus.CAPPED


def test_unique_complete_memstore_producer_proves_finite_readback() -> None:
    xml = """<setup rngSeed="1">
        <memstore id="mem"/>
        <generate name="z_producer" targetEntity="shared" count="8" target="mem">
            <key name="id" generator="IncrementGenerator"/>
        </generate>
        <generate name="a_reader" source="mem" type="shared" distribution="ordered"/>
    </setup>"""

    result = _execute_source(xml, max_count=16)

    products = {product.name: product for product in result.captured.products}
    assert products["z_producer"].capture.status is CaptureStatus.COMPLETE
    reader = products["a_reader"]
    assert len(reader.rows) == 8
    assert reader.capture.status is CaptureStatus.EXHAUSTED
    assert reader.capture.complete
    assert reader.capture.requested == reader.capture.observed == 8
    assert reader.capture.limit == 16


def test_memstore_producer_is_capped_at_global_bound() -> None:
    xml = """<setup rngSeed="1">
        <memstore id="mem"/>
        <generate name="producer" count="8" target="mem">
            <key name="id" generator="IncrementGenerator"/>
        </generate>
    </setup>"""

    result = _execute_source(xml, max_count=4)

    products = {product.name: product for product in result.captured.products}
    assert products["producer"].capture.status is CaptureStatus.CAPPED
    assert len(products["producer"].rows) == 4
    assert products["producer"].capture.limit == 4


def test_memstore_readback_cannot_reuse_the_producers_global_budget() -> None:
    xml = """<setup rngSeed="1">
        <memstore id="mem"/>
        <generate name="producer" count="20" target="mem">
            <key name="id" generator="IncrementGenerator"/>
        </generate>
        <generate name="reader" source="mem" type="producer" distribution="ordered"/>
    </setup>"""

    result = _execute_source(xml, max_count=10)

    assert not result.ok
    assert not result.captured.products


def test_memstore_read_without_generate_producer_is_unknown(tmp_path: Path) -> None:
    (tmp_path / "seed.scr.py").write_text(
        "mem.consume(('shared', [{'id': 1}, {'id': 2}]))\n",
        encoding="utf-8",
    )
    descriptor = tmp_path / "datamimic.xml"
    descriptor.write_text(
        '<setup rngSeed="1"><memstore id="mem"/><execute uri="seed.scr.py"/>'
        '<generate name="reader" source="mem" type="shared" distribution="ordered"/>'
        "</setup>",
        encoding="utf-8",
    )

    result = _execute_file(
        descriptor,
        allow_side_effects=True,
        max_count=10,
    )

    assert result.ok
    reader = result.captured.products[0]
    assert len(reader.rows) == 2
    assert reader.capture.status is CaptureStatus.UNKNOWN
    assert "no captured producer" in reader.capture.reason


def test_ambiguous_memstore_producers_fail_closed_unknown() -> None:
    xml = """<setup rngSeed="1">
        <memstore id="mem"/>
        <generate name="producer_a" targetEntity="shared" count="2" target="mem">
            <key name="id" generator="IncrementGenerator"/>
        </generate>
        <generate name="producer_b" targetEntity="shared" count="2" target="mem">
            <key name="id" generator="IncrementGenerator"/>
        </generate>
        <generate name="reader" source="mem" type="shared" distribution="ordered"/>
    </setup>"""

    result = _execute_source(xml, max_count=10)

    reader = next(product for product in result.captured.products if product.name == "reader")
    assert len(reader.rows) == 4
    assert reader.capture.status is CaptureStatus.UNKNOWN
    assert "multiple possible producers" in reader.capture.reason


def test_memstore_producer_cycle_fails_closed_unknown(tmp_path: Path) -> None:
    (tmp_path / "seed.scr.py").write_text(
        "store_a.consume(('entity_a', [{'id': 1}]))\nstore_b.consume(('entity_b', [{'id': 2}]))\n",
        encoding="utf-8",
    )
    descriptor = tmp_path / "datamimic.xml"
    descriptor.write_text(
        '<setup rngSeed="1"><memstore id="store_a"/><memstore id="store_b"/>'
        '<execute uri="seed.scr.py"/>'
        '<generate name="product_a" source="store_b" sourceEntity="entity_b" '
        'target="store_a" targetEntity="entity_a" distribution="ordered"/>'
        '<generate name="product_b" source="store_a" sourceEntity="entity_a" '
        'target="store_b" targetEntity="entity_b" distribution="ordered"/>'
        "</setup>",
        encoding="utf-8",
    )

    products = {
        product.name: product
        for product in _execute_file(
            descriptor,
            allow_side_effects=True,
            max_count=10,
        ).captured.products
    }

    assert products["product_a"].capture.status is CaptureStatus.UNKNOWN
    assert products["product_b"].capture.status is CaptureStatus.UNKNOWN
    assert any(
        "cycle" in product.capture.reason or "not proven complete" in product.capture.reason
        for product in products.values()
    )


def test_timeout_terminates_and_reaps_engine_run(tmp_path: Path) -> None:
    component = tmp_path / "slow.scr.py"
    component.write_text(
        "import time\n"
        "from datamimic_ce.domains.domain_core.base_literal_generator import BaseLiteralGenerator\n"
        "class SlowGenerator(BaseLiteralGenerator):\n"
        "    def generate(self):\n"
        "        time.sleep(2)\n"
        "        return 1\n",
        encoding="utf-8",
    )
    descriptor = tmp_path / "datamimic.xml"
    descriptor.write_text(
        '<setup><execute uri="slow.scr.py"/><generate name="one" count="1">'
        '<key name="x" generator="SlowGenerator()"/></generate></setup>',
        encoding="utf-8",
    )
    started = time.perf_counter()

    result = _execute_file(
        descriptor,
        allow_side_effects=True,
        timeout_seconds=1,
    )

    elapsed = time.perf_counter() - started
    assert elapsed <= 5
    assert not result.ok
    assert result.diagnostics[0].code is AuthoringSystemDiagnosticCode.TIMEOUT


def test_successful_dry_run_executes_engine_once(
    tmp_path: Path,
) -> None:
    # #869: the marker lives inside the private workspace, so the captured row is the observable evidence. A marker
    # outside the workspace is now refused even when side effects are allowed.
    component = tmp_path / "counting.scr.py"
    component.write_text(
        "from pathlib import Path\n"
        "from datamimic_ce.domains.domain_core.base_literal_generator import BaseLiteralGenerator\n"
        "MARKER = Path('count.txt')\n"
        "class CountingGenerator(BaseLiteralGenerator):\n"
        "    def generate(self):\n"
        "        previous = MARKER.read_text() if MARKER.exists() else ''\n"
        "        MARKER.write_text(previous + 'run\\n')\n"
        "        return len(previous.splitlines()) + 1\n",
        encoding="utf-8",
    )
    descriptor = tmp_path / "datamimic.xml"
    descriptor.write_text(
        '<setup rngSeed="1"><execute uri="counting.scr.py"/>'
        '<generate name="one" count="1"><key name="x" '
        'generator="CountingGenerator()"/></generate></setup>',
        encoding="utf-8",
    )

    result = _execute_file(descriptor, allow_side_effects=True)

    assert result.ok, result.diagnostics
    assert [dict(row) for row in result.captured.products[0].rows] == [{"x": 1}]
    assert not (tmp_path / "count.txt").exists(), "the private copy, not the workspace, received the write"


def test_implicit_series_is_one_window_under_a_row_limit() -> None:
    xml = (
        '<setup><generate name="rows" start="2026-01-01T00:00:00" '
        'end="2026-01-01T03:00:00" interval="PT1H" pageSize="2">'
        '<key name="step" script="ts.step"/></generate></setup>'
    )
    result = _execute_source(xml, max_count=3)
    assert result.ok, result.diagnostics
    product = result.captured.products[0]
    assert [row["step"] for row in product.rows] == [0, 1, 2]
    assert product.capture.requested == product.capture.observed == 3
    assert product.capture.status is CaptureStatus.COMPLETE
    over = _execute_source(xml, max_count=2)
    assert not over.ok
    assert over.diagnostics[0].code == "I800"


def test_weighted_draws_do_not_prove_file_exhaustion(tmp_path: Path) -> None:
    (tmp_path / "rows.wgt.ent.csv").write_text("id|weight\n1|1\n2|2\n", encoding="utf-8")
    descriptor = tmp_path / "model.xml"
    descriptor.write_text(
        '<setup rngSeed="1"><generate name="rows" source="rows.wgt.ent.csv" weightColumn="weight" count="2"/></setup>',
        encoding="utf-8",
    )
    result = _execute_file(descriptor, max_count=3)
    assert result.ok, result.diagnostics
    product = result.captured.products[0]
    assert product.capture.requested == product.capture.observed == 2
    assert product.capture.status is CaptureStatus.COMPLETE


def test_bounded_limit_cannot_supply_a_missing_weighted_count(tmp_path: Path) -> None:
    (tmp_path / "rows.wgt.ent.csv").write_text("id|weight\n1|1\n2|2\n", encoding="utf-8")
    descriptor = tmp_path / "model.xml"
    descriptor.write_text('<setup><generate name="rows" source="rows.wgt.ent.csv" weightColumn="weight"/></setup>')
    result = _execute_file(descriptor, max_count=3)
    assert not result.ok
    assert result.diagnostics[0].code == "I983"
