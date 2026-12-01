"""Current authoring instructions remain executable through the public CLI."""

import ast
import json
import re
from pathlib import Path

import typer
from typer.testing import CliRunner

from datamimic_ce.interfaces.cli import app
from tests_ce.documentation_contract_fixtures import ROOT, _build, _projects


def test_agent_facing_readme_relative_links_resolve() -> None:
    readme = ROOT / "README.md"
    missing = []
    for target in re.findall(r"\[[^]]+\]\(([^)]+)\)", readme.read_text()):
        path = target.partition("#")[0]
        if path and "://" not in path and not path.startswith("#") and not (readme.parent / path).exists():
            missing.append(target)
    assert missing == []


def test_agents_md_points_to_the_running_document_and_build_schemas() -> None:
    content = (ROOT / "AGENTS.md").read_text()
    assert "datamimic authoring schema" in content
    assert "schema --name build_request_v5" in content
    assert "acceptance/build.json" in content


def test_agents_md_embedded_project_builds_ready(tmp_path: Path) -> None:
    result = _build(_projects(ROOT / "AGENTS.md")[0], tmp_path)
    assert result["outcome"] == "ready", result
    assert result["evidence"][0]["count"] == 3


def test_documented_random_fk_warning_holds(tmp_path: Path) -> None:
    entry, acceptance = _projects(ROOT / "docs/examples/authoring.md")[0]
    entry = entry.replace('name="parents" count="2"', 'name="parents" count="4"').replace(
        '<key name="parent_id" script="parent.id"/>', '<key name="parent_id" type="int" min="1" max="4"/>'
    )
    acceptance["expectations"][0]["count"] = 4
    result = _build((entry, acceptance), tmp_path)
    assert result["outcome"] == "rejected", "Random FK membership must not establish per-parent correctness."
    assert result["phase"] == "expectation", result
    assert result["diagnostics"][0]["path"] == ["product_roles", 1]


def test_documentation_index_does_not_teach_historical_benchmark_commands() -> None:
    index = (ROOT / "docs/README.md").read_text()
    assert "benchmarks/dsl-authoring" not in index


def test_agent_cli_discovery_uses_the_same_public_contract() -> None:
    runner = CliRunner()
    capabilities = runner.invoke(app, ["authoring", "capabilities"])
    assert capabilities.exit_code == 0, capabilities.stdout
    assert "generate" in json.loads(capabilities.stdout)["element"]
    schema = runner.invoke(app, ["authoring", "schema", "--name", "build_request_v5"])
    assert schema.exit_code == 0, schema.stdout
    assert "expectations" in json.loads(schema.stdout)["properties"]
    element = runner.invoke(app, ["authoring", "capability", "--domain", "element", "--name", "generate"])
    assert element.exit_code == 0, element.stdout
    assert json.loads(element.stdout)["capability"]["name"] == "generate"


def test_authoring_guidance_explains_proof_and_execution_boundaries() -> None:
    # Read the declared help, not the rendered panel: Rich wraps and colours it by terminal width.
    authoring = typer.main.get_command(app).commands["authoring"].commands

    def declared_help(name: str) -> str:
        command = authoring[name]
        return " ".join(" ".join([command.help or "", *(param.help or "" for param in command.params)]).split())

    build, run, dry = declared_help("build"), declared_help("run-project"), declared_help("dry-run")
    overview = json.loads(CliRunner().invoke(app, ["authoring", "reference", "--topic", "overview"]).stdout)["content"]
    assert "Exit code 3: ready_with_gaps" in build
    assert "ready_with_gaps" in run and "exit code 0" in run
    assert "outside the project" in run and "output/" in run
    assert "acceptance/build.json" in dry and "--max-count" in dry
    assert "datamimic.xml" in overview and "acceptance/build.json" in overview
    assert "transient" in overview and "Author DM JSON, compile to XML" not in overview
    for path in (
        ROOT / "AGENTS.md",
        ROOT / "plugins/datamimic/skills/generate-test-data/references/ce.md",
    ):
        text = " ".join(path.read_text().split())
        assert "ready_with_gaps" in text and "exit code 3" in text
        assert "run-project" in text and "exit code 0" in text
        assert "sample" in text and "real data" in text


def _effect_matrix_section() -> str:
    matrix = (ROOT / "docs/mcp_quickstart.md").read_text()
    heading = "## Offline and external-effect guarantees"
    assert heading in matrix
    return matrix.split(heading, 1)[1].split("\n## ", 1)[0]


def _registered_mcp_tool_names() -> set[str]:
    tree = ast.parse((ROOT / "datamimic_ce/interfaces/mcp/server.py").read_text())
    return {
        call.args[0].value
        for call in ast.walk(tree)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "tool"
        and call.args
        and isinstance(call.args[0], ast.Constant)
        and isinstance(call.args[0].value, str)
        and call.args[0].value.startswith("datamimic_")
    }


def test_effect_guarantees_matrix_covers_registered_operations() -> None:
    section = _effect_matrix_section()
    operation_cells = [line.split("|")[1] for line in section.splitlines() if line.startswith("| `")]
    tokens = {token for cell in operation_cells for token in re.findall(r"`([^`]+)`", cell)}
    cli_commands = {f"authoring {name}" for name in typer.main.get_command(app).commands["authoring"].commands}
    mcp_tools = _registered_mcp_tool_names()
    assert cli_commands and mcp_tools
    for name in cli_commands | mcp_tools:
        assert any(
            token.startswith(name) and (len(token) == len(name) or token[len(name)].isspace()) for token in tokens
        ), name
    for path in (ROOT / "llms.txt", ROOT / "AGENTS.md", ROOT / "docs/agent_plugin.md"):
        assert "mcp_quickstart.md#offline-and-external-effect-guarantees" in path.read_text()
    skill = (ROOT / "plugins/datamimic/skills/generate-test-data/SKILL.md").read_text()
    assert "docs/mcp_quickstart.md#offline-and-external-effect-guarantees" in skill


def test_effect_guarantees_matrix_states_outside_writes_are_refused() -> None:
    section = _effect_matrix_section()
    side_effect_row = next(
        line for line in section.splitlines() if "--allow-side-effects" in line and "datamimic_run" in line
    )
    assert "Project-relative file targets are written into the private copy and deleted with it" in side_effect_row
    assert "outside file targets are refused with a located `I605`" in side_effect_row
    assert "This includes SQLite database files." in side_effect_row
    assert "Declared network database, MongoDB and Kafka-like targets may write" in side_effect_row
    assert "lint-unknown targets are refused" in side_effect_row
    compact = " ".join(section.split())
    assert "loads the current working directory's `.env`" in compact
    assert "`ok` from a bounded `run` does not guarantee retained project-relative files" in compact
    false_claims = (
        "files stay in a private copy that is deleted",
        "File writes stay in the private copy and are deleted",
        "absolute or outside file targets are real writes that persist",
        "absolute or outside file targets and DB/MongoDB/Kafka-like effects persist",
        "The result warning understates that scope",
        "`ok` from a bounded `run` only guarantees retention for project-relative file targets",
        "A declared SQLite target may create",
    )
    for path in (
        ROOT / "AGENTS.md",
        ROOT / "docs/agent_plugin.md",
        ROOT / "docs/mcp_quickstart.md",
        ROOT / "docs/releases/5.0.md",
        ROOT / "llms.txt",
        ROOT / "plugins/datamimic/skills/generate-test-data/SKILL.md",
    ):
        text = path.read_text()
        assert not any(claim in text for claim in false_claims), path
        compact_text = " ".join(text.split())
        assert "outside file targets" in compact_text and "I605" in compact_text, path
        assert "SQLite" in compact_text and "network database" in compact_text, path


def test_effect_guarantees_describe_the_user_code_boundary() -> None:
    for path in (
        ROOT / "AGENTS.md",
        ROOT / "docs/agent_plugin.md",
        ROOT / "docs/mcp_quickstart.md",
        ROOT / "llms.txt",
        ROOT / "plugins/datamimic/skills/generate-test-data/SKILL.md",
    ):
        text = " ".join(path.read_text().split())
        for phrase in (
            "includes, properties and profiles",
            "`sqlite3.connect`",
            "`sqlite3.Connection`",
            "`ATTACH`",
            "`VACUUM INTO`",
            "not a sandbox against deliberate circumvention",
            "ctypes, native extensions, subprocesses or another SQLite build",
            "user-code premise requires trusted code",
            "bounded Python checker applies in the stricter mode without side effects",
        ):
            assert phrase in text, (path, phrase)


def test_effect_guarantees_matrix_matches_bounded_source_and_windows_lifecycle() -> None:
    section = _effect_matrix_section()
    compact = " ".join(section.split())
    assert "parent preflight refuses" in compact and "before the child starts" in compact
    assert "child's bounded reader scope refuses drive-relative values and sources" in compact
    assert "`datamimic run`, the Python API and the real run behind" in compact
    assert "starts the CE child with kill-on-close" in compact
    for operation in ("authoring dry-run -", "authoring run - --allow-side-effects", "authoring build <project>"):
        row = next(line for line in section.splitlines() if line.startswith(f"| `{operation}`"))
        assert "I605" in row, operation
        assert "parent preflight" in row and "child reader scope" in row, operation

    executor = (ROOT / "datamimic_ce/authoring/adapters/bounded_executor.py").read_text()
    assert "for element in tree.iter():" in executor
    assert "source_outside_reason(value)" in executor
    assert "outside_target_project_error(" in executor
    assert "_source_refusal(error, request)" in executor
    child = (ROOT / "datamimic_ce/authoring/adapters/bounded_executor_child.py").read_text()
    assert "bounded_source_read_scope()" in child
    assert "_contain_side_effect_writes(" in child
    factory = (ROOT / "datamimic_ce/errors/factory.py").read_text()
    assert "_PRE_READ_OUTSIDE_REASONS" in factory
    assert "if _source_containment.get() and source_outside_reason" in factory
    runner = (ROOT / "datamimic_ce/authoring/adapters/project_runner.py").read_text()
    assert "kill_on_close=True" in runner
    assert "job.keep_tree_on_close()" in runner
    release = (ROOT / "docs/releases/5.0.md").read_text()
    assert "its job has no kill-on-close" not in release
    assert "(#868)" in release
