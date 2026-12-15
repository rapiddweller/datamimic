# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Follow a customer key change from inspection through candidate validation and real Build."""

import json
from hashlib import sha256
from pathlib import Path

import pytest
from typer.testing import CliRunner

from datamimic_ce.authoring import create_authoring_application, open_model_inspection
from datamimic_ce.authoring.contracts import CandidateFileEdit, ReadyBuild
from datamimic_ce.interfaces.cli import app

ORDERS = "model/orders.xml"
ACCEPTANCE = "acceptance/build.json"


def _change_key(root: Path) -> list[CandidateFileEdit]:
    edits = []
    for path, old, new in (
        (ORDERS, "parent.customer_no", "parent.account_id"),
        (ACCEPTANCE, '"customer_no"', '"account_id"'),
    ):
        raw = (root / path).read_bytes()
        edits.append(
            CandidateFileEdit(
                path=path, expected_revision=sha256(raw).hexdigest(), content=raw.decode().replace(old, new)
            )
        )
    return edits


def _snapshot(root: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_inspect_change_and_prove_foreign_key(project_dir: Path) -> None:
    before = _snapshot(project_dir)
    query = open_model_inspection(project_dir)
    (customer,) = query.model_overview("customers", identify=True).products
    (relation,) = query.inspect_relationships("orders", identify=True).relationships
    assert customer.declaration_id and relation.parent_declaration_id == customer.declaration_id
    assert customer.fields and relation.parent_field_id == customer.fields[0].field_id
    refs = query.field_references(
        "customers", ("customer_no",), declaration_id=customer.declaration_id, field_id=relation.parent_field_id
    )
    assert [(ref.kind, ref.pointer) for ref in refs.references] == [
        ("product_role", "/product_roles/0/field"),
        ("foreign_key_parent", "/product_roles/1/role/parent_field"),
        ("parent_field_reference", "orders.customer_id"),
    ]
    edits = _change_key(project_dir)
    incomplete = query.validate_candidate(edits[1:])
    assert incomplete.outcome == "rejected"
    assert any("exact parent field" in error.message for error in incomplete.diagnostics)
    checked = query.validate_candidate(edits, identify=True)
    assert checked.outcome == "ready" and checked.relationships
    (proposed,) = checked.relationships.relationships
    assert proposed.parent_field == "account_id" and proposed.evidence.resolved and not proposed.evidence.observed
    assert _snapshot(project_dir) == before

    writer = create_authoring_application(workspace_root=project_dir)
    assert writer.apply_candidate(edits, identify=True).outcome == "applied"
    assert query.inspect_relationships(identify=True) == checked.relationships
    assert query.validate_candidate(edits).outcome == "rejected"
    assert (
        query.field_references("customers", ("customer_no",), declaration_id=customer.declaration_id).outcome
        == "rejected"
    )
    proof = writer.build()
    assert isinstance(proof, ReadyBuild)
    rows = {product.name: product.rows for product in proof.evidence}
    accounts = [row["account_id"] for row in rows["customers"]]
    assert len(set(accounts)) == 2
    assert [row["customer_id"] for row in rows["orders"]] == [value for value in accounts for _ in range(2)]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_static_transports_need_neither_execution_nor_full_catalog(
    project_dir: Path, monkeypatch: pytest.MonkeyPatch, anyio_backend: str
) -> None:
    client_type = pytest.importorskip("fastmcp.client").Client
    from datamimic_ce.authoring.adapters.bounded_executor import CeBoundedExecutor
    from datamimic_ce.authoring.adapters.catalog import CeDslCatalog
    from datamimic_ce.authoring.adapters.project_runner import CeProjectRunner
    from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext
    from datamimic_ce.interfaces.mcp.server import create_server

    def unexpected(*args, **kwargs):
        pytest.fail("A static query constructed the execution or edit stack, or requested the full catalog")

    edits = _change_key(project_dir)
    legacy = create_authoring_application(workspace_root=project_dir)
    cases = [
        ("model-overview", ["--product", "customers"], {"product": "customers"}, legacy.model_overview("customers")),
        (
            "field-references",
            ["--product", "customers", "--field-path", "customer_no"],
            {"product": "customers", "field_path": ["customer_no"]},
            legacy.field_references("customers", ("customer_no",)),
        ),
        ("model-relationships", ["--identify"], {"identify": True}, legacy.inspect_relationships(identify=True)),
        ("validate-candidate", [], {"edits": [edit.model_dump() for edit in edits]}, legacy.validate_candidate(edits)),
    ]
    for adapter in (CeBoundedExecutor, CeProjectRunner, AuthoringWorkspaceContext):
        monkeypatch.setattr(adapter, "__init__", unexpected)
    monkeypatch.setattr(CeDslCatalog, "snapshot", unexpected)
    before = _snapshot(project_dir)
    async with client_type(create_server()) as client:
        for name, options, arguments, expected in cases:
            cli = CliRunner().invoke(
                app, ["authoring", name, str(project_dir), *options], input=json.dumps(arguments.get("edits", []))
            )
            assert cli.exit_code == 0, cli.exception
            mcp = await client.call_tool(
                "datamimic_" + name.replace("-", "_"), {"project": str(project_dir), **arguments}
            )
            assert json.loads(cli.stdout) == json.loads(mcp.content[0].text) == json.loads(expected.model_dump_json())
    assert _snapshot(project_dir) == before
