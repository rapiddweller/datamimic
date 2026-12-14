import pytest

from datamimic_ce.authoring.domain.dm_json import DmJsonDocumentV1
from datamimic_ce.authoring.domain.environments import DatabaseEnvironmentBinding, MongoDbEnvironmentBinding


def document(children):
    return DmJsonDocumentV1.model_validate({"root": {"kind": "setup", "children": children}})


def test_policy_keeps_ce_count_semantics_for_sources_and_nested_counts():
    from datamimic_ce.authoring.adapters.bounded_execution_policy import CeBoundedExecutionPolicy

    task = document(
        [
            {
                "kind": "generate",
                "properties": {"name": "rows", "source": "input.csv"},
                "children": [{"kind": "generate", "properties": {"name": "children", "count": "parent.n"}}],
            }
        ]
    )
    assert CeBoundedExecutionPolicy().diagnostics(task) == ()


# A literal include is admitted here; the include graph walk of Build and dry-run checks it and its steps.
@pytest.mark.parametrize("node", [{"kind": "execute", "content": {"kind": "script", "value": "print(1)"}}])
def test_policy_rejects_unproven_nested_execution(node):
    from datamimic_ce.authoring.adapters.bounded_execution_policy import CeBoundedExecutionPolicy

    diagnostics = CeBoundedExecutionPolicy().diagnostics(document([node]))
    assert diagnostics and diagnostics[0].phase.value == "policy"
    assert diagnostics[0].path == ("document", "root", "children", 0)


def test_environment_bindings_validate_identity_family_and_duplicates():
    from datamimic_ce.authoring.domain.environment_bindings import validate_environment_bindings

    task = document([{"kind": "database", "properties": {"id": "primary"}}])
    assert (
        validate_environment_bindings(task, (DatabaseEnvironmentBinding(environment="primary", family="database"),))
        == ()
    )

    missing = validate_environment_bindings(task, ())[0]
    assert missing.code.value == "unknown_environment"
    assert missing.message == "Client declaration has no binding whose environment equals this client id."
    assert "Client declaration has no supplied host binding." not in missing.message
    assert "environment_bindings[].environment" in missing.remediation
    assert "<database> or <mongodb> id" in missing.remediation
    assert "typed ID-only binding" not in missing.remediation

    wrong = MongoDbEnvironmentBinding(environment="primary", family="mongodb")
    mismatch = validate_environment_bindings(task, (wrong,))[0]
    assert mismatch.code.value == "environment_family_mismatch"
    assert mismatch.message == "Binding family does not match this client id's family."
    assert "Client declaration and supplied binding have different families." not in mismatch.message
    assert "environment_bindings[].environment" in mismatch.remediation
    assert validate_environment_bindings(task, (wrong, wrong))[0].code.value == "duplicate_environment_binding"


def test_file_delivery_requires_a_target_on_each_product():
    from datamimic_ce.authoring.adapters.bounded_execution_policy import CeBoundedExecutionPolicy

    task = document(
        [
            {
                "kind": "generate",
                "properties": {"name": "parents", "count": 1, "target": "JSON"},
                "children": [{"kind": "generate", "properties": {"name": "children", "count": 1}}],
            }
        ]
    )
    findings = CeBoundedExecutionPolicy().diagnostics(task)
    assert any(item.rule == "DM407" for item in findings)


def test_dm407_says_that_an_empty_target_does_not_count():
    from datamimic_ce.authoring.adapters.bounded_execution_policy import CeBoundedExecutionPolicy

    task = document(
        [
            {"kind": "generate", "properties": {"name": "delivered", "count": 1, "target": "JSON"}},
            {"kind": "generate", "properties": {"name": "undelivered", "count": 1, "target": ""}},
        ]
    )
    findings = [item for item in CeBoundedExecutionPolicy().diagnostics(task) if item.rule == "DM407"]
    assert len(findings) == 1
    assert 'An empty target="" does not count' in findings[0].message
    assert "has no target" not in findings[0].message
    assert 'An empty target="" is the same as no target' in findings[0].remediation


def test_project_file_delivery_keeps_invalid_and_missing_targets_separate():
    from datamimic_ce.authoring.adapters.bounded_execution_policy import CeBoundedExecutionPolicy

    task = document(
        [
            {"kind": "generate", "properties": {"name": "invalid", "count": 1, "target": "JSON(size=)"}},
            {"kind": "generate", "properties": {"name": "missing", "count": 1, "target": " , "}},
        ]
    )
    sibling = document([{"kind": "generate", "properties": {"name": "file", "count": 1, "target": "JSON()"}}])
    issues = CeBoundedExecutionPolicy().diagnostics(task, (sibling,))
    assert len(issues) == 2
    assert issues[0].message == "Target declaration is invalid."
    assert issues[0].path == ("document", "root", "children", 0, "properties", "target")
    assert issues[1].rule == "DM407"
    assert issues[1].path == ("document", "root", "children", 1, "properties", "target")
