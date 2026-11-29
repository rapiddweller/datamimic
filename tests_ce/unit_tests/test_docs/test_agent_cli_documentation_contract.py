"""Current authoring instructions remain executable through the public CLI."""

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


def test_effect_guarantees_matrix_is_discoverable_from_agent_docs() -> None:
    matrix = (ROOT / "docs/mcp_quickstart.md").read_text()
    assert "## Offline and external-effect guarantees" in matrix
    assert "does not block `socket.connect`" in matrix
    assert "not runtime containment" in matrix
    assert "CE has no separate Kafka" in matrix
    assert "`allow_side_effects`" in matrix and "disables that containment" in matrix
    for name in (
        "authoring version",
        "authoring schema",
        "authoring capabilities",
        "authoring capability",
        "authoring reference",
        "authoring compile",
        "authoring decompile",
        "authoring init",
        "authoring lint",
        "authoring dry-run",
        "authoring run",
        "authoring build",
        "authoring run-project",
        "authoring export-contract",
        "datamimic_version",
        "datamimic_schema",
        "datamimic_capabilities",
        "datamimic_capability",
        "datamimic_reference",
        "datamimic_compile",
        "datamimic_decompile",
        "datamimic_init",
        "datamimic_lint",
        "datamimic_dry_run",
        "datamimic_run",
        "datamimic_build",
        "datamimic_run_project",
        "datamimic_run_project_unverified",
    ):
        assert f"`{name}" in matrix, name
    for path in (ROOT / "llms.txt", ROOT / "AGENTS.md", ROOT / "docs/agent_plugin.md"):
        assert "mcp_quickstart.md#offline-and-external-effect-guarantees" in path.read_text()
    skill = (ROOT / "plugins/datamimic/skills/generate-test-data/SKILL.md").read_text()
    assert "docs/mcp_quickstart.md#offline-and-external-effect-guarantees" in skill
