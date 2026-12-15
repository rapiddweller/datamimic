# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""An included order and the next invoice use the properties visible at their declaration."""

from pathlib import Path, PurePosixPath

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext
from datamimic_ce.authoring.contracts import LintRequest, ReadyBuild

ENTRY = PurePosixPath("datamimic.xml")


def test_build_keeps_the_two_property_scopes_separate(project_dir: Path) -> None:
    app = create_authoring_application(project_dir, descriptor_path=ENTRY)
    assert app.lint(LintRequest(xml=(project_dir / ENTRY).read_text())).ok
    result = app.build()
    assert isinstance(result, ReadyBuild), result.diagnostics
    assert {product.name: product.rows for product in result.evidence} == {
        "orders": ({"origin": "first"}, {"origin": "first"}),
        "invoices": ({"origin": "second"},),
    }


def test_lint_uses_the_checked_properties_until_the_next_request(
    project_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_authoring_application(project_dir, descriptor_path=ENTRY)
    request = LintRequest(xml=(project_dir / ENTRY).read_text())
    first = project_dir / "conf/first.properties"
    read = AuthoringWorkspaceContext.read_resource_bytes

    def change_after_read(self, path, **kwargs):
        data = read(self, path, **kwargs)
        if path == first:
            first.write_text("sink=unknown_destination\nlabel=first\n")
        return data

    with monkeypatch.context() as patch:
        patch.setattr(AuthoringWorkspaceContext, "read_resource_bytes", change_after_read)
        assert app.lint(request).ok
    result = app.lint(request)
    assert not result.ok
    (error,) = result.diagnostics
    assert error.rule == "DM401" and error.location is not None
    assert (error.location.file, error.location.line, error.location.include_chain) == (
        "model/orders.xml",
        2,
        ("datamimic.xml",),
    )
    assert "unknown_destination" not in result.model_dump_json()


def test_flat_property_cannot_supply_a_nested_reference(project_dir: Path) -> None:
    (project_dir / "conf/first.properties").write_text("sink.name=CSV\nlabel=first\n")
    step = project_dir / "model/orders.xml"
    step.write_text(step.read_text().replace("{sink}", "{sink.name}"))
    app = create_authoring_application(project_dir, descriptor_path=ENTRY)
    result = app.lint(LintRequest(xml=(project_dir / ENTRY).read_text()))
    assert not result.ok
    assert [(item.rule, item.path) for item in result.diagnostics] == [
        ("DM401", ("include", "model/orders.xml", "/setup/generate", "line", 2))
    ]
