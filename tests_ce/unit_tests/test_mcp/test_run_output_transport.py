"""Recorded CSV output is bounded, contained, and consistent across transports."""

import json
import os
from hashlib import sha256
from pathlib import Path

import pytest
from typer.testing import CliRunner

Client = pytest.importorskip("fastmcp.client").Client

from fastmcp import Context  # noqa: E402

from datamimic_ce.interfaces.cli import app  # noqa: E402
from datamimic_ce.interfaces.mcp.server import create_server  # noqa: E402

pytestmark = pytest.mark.anyio
_RECORD = "docs/runs/20261203T100000Z_task"
_OUTPUT = "output/task/rooms.csv"
_CONTENT = b"building|room\n1|A\n1|B\n"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def stdio_context(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Context, "transport", property(lambda _: "stdio"))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    record_dir = tmp_path / _RECORD
    record_dir.mkdir(parents=True)
    artifact = tmp_path / _OUTPUT
    artifact.parent.mkdir(parents=True)
    artifact.write_bytes(_CONTENT)
    record = {
        "schema_version": "1",
        "task_id": "task",
        "actor": None,
        "started_utc": "2026-12-03T10:00:00Z",
        "ended_utc": "2026-12-03T10:00:01Z",
        "ce_version": "test",
        "python_version": "test",
        "commit": None,
        "param_names": [],
        "proof": None,
        "outcome": "completed",
        "exit_code": 0,
        "duration_seconds": 1.0,
        "outputs": [{"path": _OUTPUT, "bytes": len(_CONTENT), "sha256": sha256(_CONTENT).hexdigest()}],
        "output_count": 1,
        "log": "run.log",
    }
    (record_dir / "run.json").write_text(json.dumps(record))
    return tmp_path


def payload(result):
    return json.loads(result.content[0].text)


async def test_csv_read_is_opt_in_and_matches_cli(project: Path) -> None:
    async with Client(create_server()) as default:
        assert "datamimic_read_run_output" not in {tool.name for tool in await default.list_tools()}
    server = create_server(workspace_root=project, enable_output_reading=True)
    args = {"project": str(project), "record_path": _RECORD, "artifact_path": _OUTPUT, "limit": 12}
    async with Client(server) as client:
        first = payload(await client.call_tool("datamimic_read_run_output", args))
        second = payload(await client.call_tool("datamimic_read_run_output", {**args, "offset": first["next_offset"]}))
    assert first["outcome"] == "read"
    assert first["text"] + second["text"] == _CONTENT.decode()
    assert first["artifact_sha256"] == sha256(_CONTENT).hexdigest()
    cli = CliRunner().invoke(app, ["authoring", "read-run-output", str(project), _RECORD, _OUTPUT, "--limit", "12"])
    assert cli.exit_code == 0
    assert json.loads(cli.stdout) == first


async def test_duplicate_record_entries_cannot_authorize_a_csv_read(project: Path) -> None:
    path = project / _RECORD / "run.json"
    record = json.loads(path.read_text())
    record["outputs"] *= 2
    record["output_count"] = 2
    path.write_text(json.dumps(record))

    args = {"project": str(project), "record_path": _RECORD, "artifact_path": _OUTPUT}
    async with Client(create_server(workspace_root=project, enable_output_reading=True)) as client:
        result = payload(await client.call_tool("datamimic_read_run_output", args))
    assert result["outcome"] == "rejected"
    assert result.get("text") is None


async def test_unlisted_outside_wrong_outcome_and_stale_are_refused(project: Path) -> None:
    server = create_server(workspace_root=project, enable_output_reading=True)
    args = {"project": str(project), "record_path": _RECORD, "artifact_path": _OUTPUT}
    async with Client(server) as client:
        for overrides in (
            {"record_path": "../secret"},
            {"record_path": "docs/runs/evil:stream"},
            {"record_path": _RECORD + "/run.log"},
            {"artifact_path": "output/task/unlisted.csv"},
            {"artifact_path": "../outside.csv"},
            {"artifact_path": "output/task/file:stream.csv"},
        ):
            assert (
                payload(await client.call_tool("datamimic_read_run_output", {**args, **overrides}))["outcome"]
                == "rejected"
            )
        record_path = project / _RECORD / "run.json"
        record = json.loads(record_path.read_text())
        record["outcome"] = "failed"
        record_path.write_text(json.dumps(record))
        assert payload(await client.call_tool("datamimic_read_run_output", args))["outcome"] == "rejected"
        record["outcome"] = "completed"
        record_path.write_text(json.dumps(record))
        (project / _OUTPUT).write_bytes(b"building|room\n2|C\n")
        assert payload(await client.call_tool("datamimic_read_run_output", args))["outcome"] == "rejected"


@pytest.mark.skipif(os.name != "posix", reason="symlink fixture")
async def test_symlink_and_network_are_refused(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = project / _OUTPUT
    target = project / "other.csv"
    target.write_bytes(_CONTENT)
    output.unlink()
    output.symlink_to(target)
    args = {"project": str(project), "record_path": _RECORD, "artifact_path": _OUTPUT}
    async with Client(create_server(workspace_root=project, enable_output_reading=True)) as client:
        assert payload(await client.call_tool("datamimic_read_run_output", args))["outcome"] == "rejected"
        output.unlink()
        output.write_bytes(_CONTENT)
        record_path = project / _RECORD / "run.json"
        relocated = project / "other.json"
        relocated.write_bytes(record_path.read_bytes())
        record_path.unlink()
        record_path.symlink_to(relocated)
        assert payload(await client.call_tool("datamimic_read_run_output", args))["outcome"] == "rejected"
        monkeypatch.setattr(Context, "transport", property(lambda _: "sse"))
        assert payload(await client.call_tool("datamimic_read_run_output", args))["outcome"] == "rejected"


async def test_outside_projects_are_not_probed_and_output_read_skips_dotenv(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_dotenv(*args, **kwargs):
        pytest.fail("the read-only output operation does not load project .env")

    monkeypatch.setattr("datamimic_ce.interfaces.mcp.server.dotenv_values", unexpected_dotenv)
    args = {"project": str(project), "record_path": _RECORD, "artifact_path": _OUTPUT}
    async with Client(create_server(workspace_root=project, enable_output_reading=True)) as client:
        for outside in (project.parent, project.parent / "missing"):
            result = payload(await client.call_tool("datamimic_read_run_output", {**args, "project": str(outside)}))
            assert result["message"] == "project lies outside the workspace root of this server."
        assert payload(await client.call_tool("datamimic_read_run_output", args))["outcome"] == "read"
