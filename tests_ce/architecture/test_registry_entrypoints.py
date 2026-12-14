"""Fresh-process probes for cold CLI-to-registry composition."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from datamimic_ce.errors import IssueCode

ROOT = Path(__file__).resolve().parents[2]


def _cli(cwd: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, "-m", "datamimic_ce.interfaces.cli", *arguments],
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _cold_script(cwd: Path, script: str) -> subprocess.CompletedProcess[str]:
    program = cwd / "cold_registry_probe.py"
    program.write_text(script, encoding="utf-8")
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, program.name],
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_cli_entrypoints_resolve_live_registries_outside_checkout(tmp_path: Path) -> None:
    """A cold process must compose the canonical CLI and live registries."""
    valid = tmp_path / "valid.xml"
    unsupported = tmp_path / "unsupported.xml"
    valid.write_text(
        '<setup rngSeed="1"><generate name="things" count="1"><key name="id" constant="1"/></generate></setup>',
        encoding="utf-8",
    )
    unsupported.write_text('<setup rngSeed="1"><not-registered/></setup>', encoding="utf-8")

    capabilities = _cli(tmp_path, "authoring", "capabilities")
    assert capabilities.returncode == 0, capabilities.stderr
    manifest = json.loads(capabilities.stdout)
    assert {"setup", "generate", "key"} <= set(manifest["element"])
    assert manifest["target_family"]

    accepted = _cli(tmp_path, "authoring", "lint", valid.name)
    assert accepted.returncode == 0, accepted.stderr
    assert json.loads(accepted.stdout)["ok"] is True

    rejected = _cli(tmp_path, "authoring", "lint", unsupported.name)
    assert rejected.returncode == 1
    diagnostics = json.loads(rejected.stdout)["diagnostics"]
    # A DM rule (DM101 names the element) has no catalog error; the parser refusal still carries its issue code.
    assert any(diagnostic["code"] == IssueCode.PARSER_INVALID_CHILD.value for diagnostic in diagnostics)


def test_cold_task_dispatch_keeps_statement_fallback_and_custom_registration(tmp_path: Path) -> None:
    """Task composition must not erase the generic fallback or extension registrations."""
    result = _cold_script(
        tmp_path,
        """
import importlib

from datamimic_ce.engine.dsl.api import Statement
from datamimic_ce.engine.runtime.tasks.base.dispatch import create_task
import datamimic_ce.engine.runtime.tasks as tasks

try:
    create_task(Statement("unknown", None), None)
except ValueError as error:
    assert str(error) == "Cannot create a task for statement Statement"
else:
    raise AssertionError("generic Statement dispatch must reject unsupported statements")

class CustomStatement(Statement):
    pass

@create_task.register(CustomStatement)
def create_custom_task(statement, context, pagination=None):
    return "custom-task"

assert create_task(CustomStatement("custom", None), None) == "custom-task"
importlib.reload(tasks)
assert create_task(CustomStatement("custom", None), None) == "custom-task"
""",
    )

    assert result.returncode == 0, result.stderr


def test_only_the_selected_branch_is_dispatched_and_recorded(tmp_path: Path) -> None:
    result = _cold_script(
        tmp_path,
        """
from pathlib import Path

from datamimic_ce.engine.dsl.api import ElseIfStatement, ElseStatement, IfStatement
from datamimic_ce.engine.runtime.api import run
from datamimic_ce.engine.runtime.contracts import RunRequest
from datamimic_ce.engine.runtime.tasks.base.dispatch import create_task

selected = []
build = create_task.dispatch(ElseIfStatement)

@create_task.register(ElseIfStatement)
def select(statement, context, pagination=None):
    selected.append(statement)
    return build(statement, context, pagination)

@create_task.register(IfStatement)
@create_task.register(ElseStatement)
def unexpected(statement, context, pagination=None):
    raise AssertionError("an inactive branch was constructed")

path = Path("model.xml")
path.write_text(
    '<setup multiprocessing="0"><generate name="orders" count="1" target=""><condition>'
    '<if condition="False"><key name="value" constant="wrong"/></if>'
    '<else-if condition="True"><key name="value" constant="chosen"/></else-if>'
    '<else-if condition="1 / 0"><key name="value" constant="unreachable"/></else-if>'
    '<else><key name="value" constant="wrong"/></else>'
    '</condition></generate></setup>',
    encoding="utf-8",
)
result = run(RunRequest(path, test_mode=True))
assert result.captured == {"orders": [{"value": "chosen"}]}
branch, = selected
assert branch.parent_stmt.executed_statements == {branch}
""",
    )
    assert result.returncode == 0, result.stderr


def test_cold_multiprocessing_worker_dispatches_key_tasks(tmp_path: Path) -> None:
    """A spawned worker must compose task registrations without the parent process state."""
    result = _cold_script(
        tmp_path,
        """
import json
import os
from pathlib import Path

from datamimic_ce.engine.dsl.api import GenerateStatement, Statement
from datamimic_ce.engine.runtime.api import run
from datamimic_ce.engine.runtime.contracts import RunRequest
from datamimic_ce.engine.runtime.tasks.base.dispatch import create_task
from datamimic_ce.engine.runtime.tasks.base.task import GenSubTask


class PidStatement(Statement):
    pass


class PidTask(GenSubTask):
    def __init__(self, statement):
        self._statement = statement

    @property
    def statement(self):
        return self._statement

    def execute(self, context):
        context.add_current_product_field("pid", os.getpid())


@create_task.register(PidStatement)
def create_pid_task(statement, context, pagination=None):
    return PidTask(statement)


def add_pid_statement(setup):
    generate = next(statement for statement in setup.sub_statements if isinstance(statement, GenerateStatement))
    generate.sub_statements.append(PidStatement("pid", generate))


def main() -> None:
    descriptor = Path("model.xml")
    descriptor.write_text(
        '<setup numProcess="2"><generate name="rows" count="4" pageSize="1" '
        'target="" mpPlatform="multiprocessing"/></setup>',
        encoding="utf-8",
    )
    result = run(RunRequest(descriptor, test_mode=True, statement_transformer=add_pid_statement))
    assert result.captured is not None
    assert type(result.captured) is dict
    rows = result.captured["rows"]
    assert type(rows) is list
    assert len(rows) == 4
    assert all(type(row) is dict for row in rows)
    Path("pids.json").write_text(
        json.dumps({"parent_pid": os.getpid(), "worker_pids": [row["pid"] for row in rows]}),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
""",
    )

    assert result.returncode == 0, result.stderr
    pids = json.loads((tmp_path / "pids.json").read_text(encoding="utf-8"))
    assert len(pids["worker_pids"]) == 4
    assert set(pids["worker_pids"]) - {pids["parent_pid"]}


def test_reference_dispatch_forwards_the_page_and_reads_at_execution(monkeypatch) -> None:
    from datamimic_ce.engine.dsl.api import ReferenceField, ReferenceStatement
    from datamimic_ce.engine.dsl.model.values.references.reference_model import ReferenceModel
    from datamimic_ce.engine.io.api import DataSourcePagination
    from datamimic_ce.engine.runtime.tasks.base.dispatch import create_task
    from datamimic_ce.engine.runtime.tasks.values.reference import task as reference

    statement = ReferenceStatement(
        ReferenceModel(name="customer_id", source="db", sourceType="customers", sourceKey="id"),
        [ReferenceField("customer_id", "id")],
    )
    page = DataSourcePagination(skip=2, limit=1)
    reads = []

    def load(ctx, declaration, pagination):
        reads.append((ctx, declaration, pagination))
        return [{"customer_id": 42}]

    monkeypatch.setattr(reference, "load_reference_source", load)
    task = create_task(statement, None, page)
    assert not reads
    ctx = object()
    assert isinstance(task, reference.ReferenceTask)
    assert task.execute(ctx) == 42
    assert reads == [(ctx, statement, page)]
