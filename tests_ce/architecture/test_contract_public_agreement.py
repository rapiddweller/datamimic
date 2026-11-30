# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""Keep root and mounted public lists in agreement where a boundary rule reads them."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_NAME = "architecture-contract.json"
DESCRIPTOR_STACK = "datamimic_ce.errors.context.descriptor_identity:get_descriptor_stack"

# Root-only publications reviewed in test_public_api_contract_ownership.py. ArchKeel lets a
# parent publish an outward API independently of its child's sibling-facing public list
# ("Nested and independent intent"), so these are the explicit exceptions, not silent gaps.
ROOT_ONLY_PUBLICATIONS = {
    (
        "COMP-AUTHORING",
        "datamimic_ce.authoring.bootstrap:create_authoring_application",
    ): "AUTHORING-API publishes no sibling-facing API; the factory is the outer boundary.",
    (
        "COMP-AUTHORING",
        "datamimic_ce.authoring.adapters.workspace:write_project_scaffold",
    ): "The scaffold writer is published to outer boundary callers, not to AUTHORING-ADAPTERS siblings.",
    (
        "COMP-AUTHORING",
        "datamimic_ce.authoring.adapters.workspace:init_project",
    ): "The initializer is published to outer boundary callers, not to AUTHORING-ADAPTERS siblings.",
    (
        "COMP-ERRORS",
        "datamimic_ce.errors",
    ): "The root publishes the error package facade; the mount publishes its owner modules.",
    (
        "COMP-DOMAINS",
        "datamimic_ce.domains.domain_core.contracts.generation",
    ): "The root publishes the generation module; DOMAINS-CORE publishes its named contract symbols.",
}


def _document(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _component(document: dict, component_id: str) -> dict:
    return next(component for component in document["components"] if component["id"] == component_id)


def _module(symbol: str) -> str:
    return symbol.split(":", 1)[0]


def _owns(component: dict, module: str) -> bool:
    """Packages own their descendants; an exact module owns only that exact name."""
    if module in component.get("exact_modules", []):
        return True
    return any(module == package or module.startswith(package + ".") for package in component.get("packages", []))


def _published(symbol: str, public: list[str]) -> bool:
    """A module entry publishes its export surface; a `module:Name` entry publishes one name."""
    return symbol in public or _module(symbol) in public


def _mount_components(root: Path, mount: str) -> list[tuple[str, dict]]:
    document = _document(root / mount)
    found = [(mount, component) for component in document.get("components", [])]
    for component in document.get("components", []):
        if component.get("inside"):
            found.extend(_mount_components(root, component["inside"]))
    return found


def public_agreement_issues(root: Path) -> list[str]:
    """Report root public entries a mount owns but does not publish, with both JSON paths."""
    document = _document(root / CONTRACT_NAME)
    issues: list[str] = []
    for component in document["components"]:
        mount = component.get("inside")
        if not mount:
            continue
        if not (root / mount).is_file():
            issues.append(f"{CONTRACT_NAME}:components[{component['id']}].inside names a missing mount: {mount}")
            continue
        mounted = _mount_components(root, mount)
        for index, symbol in enumerate(component.get("public", [])):
            if (component["id"], symbol) in ROOT_ONLY_PUBLICATIONS:
                continue
            root_pointer = f"{CONTRACT_NAME}:components[{component['id']}].public[{index}]"
            owners = [(path, owner) for path, owner in mounted if _owns(owner, _module(symbol))]
            if not owners:
                issues.append(
                    f"{root_pointer} ({symbol}) has no owning component in {mount}; "
                    f"check the public lists mounted below {mount}"
                )
                continue
            if not any(_published(symbol, owner.get("public", [])) for _, owner in owners):
                owner_pointers = "; ".join(f"{path}:components[{owner['id']}].public" for path, owner in owners)
                issues.append(f"{root_pointer} ({symbol}) is not published in the mount: {owner_pointers}")
    return issues


def publication_scope_issues(root: Path) -> list[str]:
    """Report public entries published by a component that does not own their module."""
    issues: list[str] = []
    for path, component in _mount_components(root, CONTRACT_NAME):
        for index, symbol in enumerate(component.get("public", [])):
            if not _owns(component, _module(symbol)):
                issues.append(
                    f"{path}:components[{component['id']}].public[{index}] ({symbol}) is outside "
                    f"components[{component['id']}].packages/exact_modules"
                )
    return issues


def _fixture(tmp_path: Path) -> Path:
    root = tmp_path / "contract-fixture"
    root.mkdir()
    shutil.copy2(ROOT / CONTRACT_NAME, root / CONTRACT_NAME)
    shutil.copytree(ROOT / "docs/architecture/inner", root / "docs/architecture/inner")
    return root


def test_mounted_public_lists_cover_root_cross_component_declarations() -> None:
    assert public_agreement_issues(ROOT) == []


def test_every_public_entry_is_owned_by_its_publishing_component() -> None:
    assert publication_scope_issues(ROOT) == []


def test_descriptor_stack_is_declared_at_both_boundaries() -> None:
    root = _document(ROOT / CONTRACT_NAME)
    errors = _document(ROOT / "docs/architecture/inner/errors/architecture-contract.json")
    assert DESCRIPTOR_STACK in _component(root, "COMP-ERRORS")["public"]
    assert DESCRIPTOR_STACK in _component(errors, "ERRORS-CONTEXT")["public"]


def test_public_agreement_negative_control_reports_both_contract_paths(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    assert public_agreement_issues(fixture) == []

    errors_path = fixture / "docs/architecture/inner/errors/architecture-contract.json"
    document = json.loads(errors_path.read_text(encoding="utf-8"))
    _component(document, "ERRORS-CONTEXT")["public"].remove(DESCRIPTOR_STACK)
    errors_path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    issues = public_agreement_issues(fixture)
    assert any(
        "architecture-contract.json:components[COMP-ERRORS].public" in issue
        and "docs/architecture/inner/errors/architecture-contract.json:components[ERRORS-CONTEXT].public" in issue
        and DESCRIPTOR_STACK in issue
        for issue in issues
    ), issues


def test_publication_scope_negative_control_reports_the_offending_entry(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    assert publication_scope_issues(fixture) == []

    errors_path = fixture / "docs/architecture/inner/errors/architecture-contract.json"
    document = json.loads(errors_path.read_text(encoding="utf-8"))
    _component(document, "ERRORS-CONTEXT")["public"].append("datamimic_ce.unrelated:ForeignType")
    errors_path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    issues = publication_scope_issues(fixture)
    assert any(
        "docs/architecture/inner/errors/architecture-contract.json:components[ERRORS-CONTEXT].public" in issue
        and "datamimic_ce.unrelated:ForeignType" in issue
        for issue in issues
    ), issues


def test_exact_module_does_not_own_a_descendant_module(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    assert publication_scope_issues(fixture) == []

    path = fixture / CONTRACT_NAME
    document = _document(path)
    symbol = "datamimic_ce.engine.io.clients:ForeignType"
    _component(document, "COMP-DISTRIBUTION").setdefault("public", []).append(symbol)
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    issues = publication_scope_issues(fixture)
    assert any(":components[COMP-DISTRIBUTION].public" in issue and symbol in issue for issue in issues), issues


def test_exact_module_does_not_make_a_descendant_an_owner(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    assert public_agreement_issues(fixture) == []

    symbol = "datamimic_ce.authoring.unrelated_leaf:ForeignType"
    root_path = fixture / CONTRACT_NAME
    root_document = _document(root_path)
    _component(root_document, "COMP-AUTHORING").setdefault("public", []).append(symbol)
    root_path.write_text(json.dumps(root_document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    authoring_path = fixture / "docs/architecture/inner/authoring/architecture-contract.json"
    authoring_document = _document(authoring_path)
    _component(authoring_document, "AUTHORING-API").setdefault("public", []).append(symbol)
    authoring_path.write_text(json.dumps(authoring_document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    issues = public_agreement_issues(fixture)
    assert any(
        ":components[COMP-AUTHORING].public" in issue and "has no owning component" in issue and symbol in issue
        for issue in issues
    ), issues
