"""Exercise a wheel's public authoring surface from an isolated temporary workspace.

The import system (loaded modules, installed distributions, package resources) is read only by the probes below,
each in a fresh ``python -I`` child. This script calls the package through its public entry points and does not read
the import system itself, so architecture analysis of the package does not have to assume it reaches every module.
"""

import argparse
import asyncio
import json
import os
import platform
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

FORBIDDEN_AFTER_IMPORT = (
    "datamimic_ce.engine.runtime",
    "datamimic_ce.engine.io",
    "datamimic_ce.interfaces.mcp",
    "datamimic_ee",
)
TRANSPORTS = ("fastmcp", "uvicorn")

# Sample the type-rule and authoring bindings in the installed interpreter before importing CE.
STDLIB_PROBE = """
import ast, builtins, collections.abc, dataclasses, enum, importlib.metadata, json
import importlib.resources.abc, sys, sysconfig, typing
from pathlib import Path

stdlib = Path(sysconfig.get_path("stdlib")).resolve()
modules = (ast, collections.abc, dataclasses, enum, importlib.metadata, importlib.resources.abc, typing)
assert all(Path(module.__file__).resolve().is_relative_to(stdlib) for module in modules)
assert type is builtins.type and str is builtins.str and type("") is str
assert type(builtins.__import__) is type(len) and builtins.__import__.__module__ == "builtins"
assert sys.gettrace() is None and sys.getprofile() is None
assert "sitecustomize" not in sys.modules and "usercustomize" not in sys.modules
assert "datamimic_ce" not in sys.modules, "startup imported CE before the launcher"
print(json.dumps({"stdlib": [module.__name__ for module in modules], "safe_path": sys.flags.safe_path}))
"""

# A fresh interpreter imports the public package and reports what that import loaded and what is installed.
IMPORT_PROBE = f"""
import importlib.metadata, importlib.resources, importlib.util, json, sys
paths = list(sys.path)
assert all(type(entry) is str for entry in paths), "sys.path must contain only plain strings"
import datamimic_ce
from datamimic_ce.authoring import create_authoring_application
forbidden, transports = {FORBIDDEN_AFTER_IMPORT!r}, {TRANSPORTS!r}
loaded = sorted(name for name in sys.modules if name.startswith(forbidden))
transport_loaded = sorted(name for name in transports if name in sys.modules)
print(json.dumps({{
    "initialized": loaded,
    "transport_loaded": transport_loaded,
    "transport_installed": sorted(name for name in transports if importlib.util.find_spec(name) is not None),
    "version": importlib.metadata.version("datamimic_ce"),
    "py_typed": importlib.resources.files("datamimic_ce").joinpath("py.typed").is_file(),
    "package": datamimic_ce.__file__,
    "paths": paths,
}}))
"""

# A fresh interpreter uses every in-process authoring operation on the project in its working directory, then
# reports whether any of them loaded an MCP or HTTP transport.
TRANSPORT_PROBE = f"""
import json, sys
from pathlib import Path
from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.contracts import (
    PROJECT_ENTRY_PATH, AuthoringSchemaId, CompileDocumentRequest, DecompileDocumentRequest, LintRequest,
    ReferenceRequest, ReferenceTopic, RunRequest,
)
application = create_authoring_application(workspace_root=Path.cwd())
schemas = [application.schema(name) for name in AuthoringSchemaId]
capabilities = application.capabilities().to_dict()
references = [application.reference(ReferenceRequest(topic=topic)).ok for topic in ReferenceTopic]
restored = application.decompile_document(
    DecompileDocumentRequest(xml=(Path.cwd() / PROJECT_ENTRY_PATH).read_text(encoding="utf-8"))
)
compiled = application.compile_document(CompileDocumentRequest(document=restored.document))
lint = application.lint(LintRequest(xml='<setup><generate count="1"/></setup>'))
dry_run = application.dry_run(
    RunRequest(xml='<setup rngSeed="7"><generate name="rows" source="rows.csv" distribution="ordered"/></setup>')
)
built = create_authoring_application(workspace_root=Path.cwd(), descriptor_path=PROJECT_ENTRY_PATH).build()
print(json.dumps({{
    "schemas": len(schemas),
    "capabilities": bool(capabilities),
    "references": all(references),
    "compiled": compiled.outcome,
    "lint_ok": lint.ok,
    "dry_run_ok": dry_run.ok,
    "build": built.outcome,
    "transport_loaded": sorted(name for name in {TRANSPORTS!r} if name in sys.modules),
}}))
"""


def probe(source, *, flags="-I"):
    """Run one probe in a fresh interpreter of this environment and return its JSON report."""
    result = subprocess.run(
        [sys.executable, flags, "-c", source], text=True, capture_output=True, timeout=180, check=False
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    lines = result.stdout.strip().splitlines()
    assert lines, result.stderr
    return json.loads(lines[-1])


def cli(*arguments, stdin=None, status=0):
    console = Path(sys.executable).with_name("datamimic")
    result = subprocess.run(
        [str(console), *arguments], input=stdin, text=True, capture_output=True, timeout=90, check=False
    )
    assert result.returncode == status, (arguments, result.stdout, result.stderr)
    assert not result.stderr, (arguments, result.stderr)
    return result.stdout


MAX_MCP_RESULT_CHARACTERS = 60_000


async def check_mcp(schemas):
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    console = Path(sys.executable).with_name("datamimic-mcp")
    launcher = Path.cwd() / "mcp launcher"
    launcher.mkdir()
    (launcher / "rows.csv").write_text("id|name\n0|WRONG_WORKSPACE\n", encoding="utf-8")
    transport = StdioTransport(
        command=str(console),
        args=["--transport", "stdio", "--workspace-root", str(Path.cwd())],
        cwd=str(launcher),
        env=dict(os.environ),
    )
    protocol_errors = []

    async def receive(message):
        if isinstance(message, Exception):
            protocol_errors.append(message)

    async with Client(transport, message_handler=receive) as client:
        tools = await client.list_tools()
        assert {item.name for item in tools} == {
            f"datamimic_{name}"
            for name in (
                "version",
                "schema",
                "capabilities",
                "capability",
                "reference",
                "compile",
                "decompile",
                "build",
                "model_overview",
                "field_references",
                "field_impact",
                "field_lineage",
                "model_relationships",
                "validate_candidate",
                "lint",
                "dry_run",
                "run",
                "run_project",
                "run_project_unverified",
                "init",
            )
        }
        version = json.loads((await client.call_tool("datamimic_version", {})).content[0].text)
        assert version["build_protocol"] == "5.0", version
        for name, schema in schemas.items():
            if len(json.dumps(schema)) > MAX_MCP_RESULT_CHARACTERS:
                # A schema over the result limit is refused with a hint, never cut.
                try:
                    await client.call_tool("datamimic_schema", {"name": name})
                except Exception as error:
                    assert "result_too_large" in str(error), name
                else:
                    raise AssertionError(f"{name} exceeds the MCP result limit and must be refused")
                continue
            result = await client.call_tool("datamimic_schema", {"name": name})
            assert json.loads(result.content[0].text) == schema, name
        result = await client.call_tool(
            "datamimic_field_references",
            {"project": str(Path.cwd()), "product": "rows", "field_path": ["id"]},
        )
        field = json.loads(result.content[0].text)
        assert field["outcome"] == "ready" and field["declaration"]["path"] == ["rows", "id"], field
        result = await client.call_tool("datamimic_build", {"project": str(Path.cwd())})
        built = json.loads(result.content[0].text)
        # The workspace holds rows.csv files that this project never reads: a gap, not a failure.
        assert built["outcome"] == "ready_with_gaps" and built["evidence"][0]["count"] == 2, built
        assert "rows.csv" in built["coverage"]["unread_data_files"], built
        result = await client.call_tool("datamimic_run_project", {"project": str(Path.cwd()), "timeout_seconds": 120})
        ran = json.loads(result.content[0].text)
        assert ran["outcome"] == "completed" and ran["exit_code"] == 0, ran
        assert ran["build_outcome"] == "ready_with_gaps" and ran["action_required"], ran
        result = await client.call_tool("datamimic_run_project_unverified", {"project": str(Path.cwd())})
        refused = json.loads(result.content[0].text)
        assert refused["outcome"] == "not_run" and refused["verification"] == "not_verified", refused
        result = await client.call_tool(
            "datamimic_dry_run",
            {
                "project": str(Path.cwd()),
                "request": {
                    "xml": '<setup rngSeed="7"><generate name="rows" source="rows.csv" distribution="ordered"/></setup>'
                },
            },
        )
        sourced = json.loads(result.content[0].text)
        assert sourced["ok"] and sourced["products"][0]["rows"][0] == {"id": "1", "name": "inside"}, sourced
    assert not protocol_errors, protocol_errors
    return len(tools)


def assert_checkout_excluded(paths, checkout):
    assert not any(Path(entry).resolve().is_relative_to(checkout) for entry in paths if entry)


def check_installed(with_mcp, checkout):
    imported = probe(IMPORT_PROBE)
    assert_checkout_excluded(imported["paths"], checkout)
    assert not imported["initialized"], f"public import initialized runtime/transport: {imported['initialized']}"
    assert not imported["transport_loaded"], imported["transport_loaded"]
    if not with_mcp:
        assert "fastmcp" not in imported["transport_installed"], "base wheel profile must exclude MCP"
        assert "uvicorn" not in imported["transport_installed"], "base wheel profile must exclude HTTP transport"
    assert imported["py_typed"], "the wheel must ship py.typed"

    import datamimic_ce
    from datamimic_ce.authoring import create_authoring_application

    origin = Path(datamimic_ce.__file__).resolve()
    assert origin.is_relative_to(Path(sysconfig.get_paths()["purelib"]).resolve()), origin
    assert Path(imported["package"]).resolve() == origin, (imported["package"], origin)
    data = Path("domains/shared/domain_data")
    tracked = subprocess.run(
        ["git", "ls-files", "-z"], cwd=checkout / "datamimic_ce" / data, capture_output=True, check=True
    )
    source = {Path(name) for name in tracked.stdout.decode().split("\0") if name}
    installed = {path.relative_to(origin.parent / data) for path in (origin.parent / data).rglob("*") if path.is_file()}
    missing, extra = sorted(source - installed), sorted(installed - source)
    assert source and not missing and not extra, (
        f"domain_data differs from {len(source)} tracked files: {len(missing)} missing {missing[:3]}, "
        f"{len(extra)} extra {extra[:3]}"
    )
    version = imported["version"]
    assert version

    shadow = Path.cwd() / "datamimic_ce"
    shadow.mkdir()
    (shadow / "__init__.py").write_text('raise RuntimeError("wrong launcher package")\n', encoding="utf-8")
    # -P matches both authoring child paths. The project is the current directory and has a shadow module.
    stdlib_shadow = Path("dataclasses.py")
    stdlib_shadow.write_text('raise RuntimeError("wrong stdlib module")\n', encoding="utf-8")
    try:
        stdlib = probe(STDLIB_PROBE, flags="-P")
        assert stdlib["safe_path"] and stdlib == probe(STDLIB_PROBE), stdlib
    finally:
        stdlib_shadow.unlink()

    from datamimic_ce.authoring.contracts import (
        PROJECT_ENTRY_PATH,
        AuthoringSchemaId,
        CompileDocumentRequest,
        DecompileDocumentRequest,
        DmJsonDocumentV1,
        LintRequest,
        ReadyBuild,
        ReadyWithGapsBuild,
        ReferenceRequest,
        ReferenceTopic,
        RejectedBuild,
        RunRequest,
    )
    from datamimic_ce.resources.api import demo_names, demo_root

    application = create_authoring_application(workspace_root=Path.cwd())
    schemas = {name.value: application.schema(name) for name in AuthoringSchemaId}
    assert len(schemas) == 16 and all(schemas.values())
    assert schemas["field_references_result_v1"]["properties"]["schema_version"]["const"] == "1"
    assert schemas["build_request_v5"]["properties"]["version"]["const"] == "5.0"
    assert "descriptor_path" in schemas["lint_request"]["properties"]
    snapshot = application.capabilities()
    assert snapshot.element_capabilities and snapshot.generator_capabilities
    capabilities = snapshot.to_dict()
    for topic in ReferenceTopic:
        assert application.reference(ReferenceRequest(topic=topic)).ok, topic

    document = DmJsonDocumentV1.model_validate(
        {
            "root": {
                "kind": "setup",
                "properties": {"rng_seed": 7},
                "children": [
                    {
                        "kind": "generate",
                        "properties": {"name": "rows", "count": 2},
                        "children": [{"kind": "key", "properties": {"name": "id", "generator": "IncrementGenerator"}}],
                    }
                ],
            }
        }
    )
    compiled = application.compile_document(CompileDocumentRequest(document=document))
    assert compiled.outcome == "ready", compiled
    restored = application.decompile_document(DecompileDocumentRequest(xml=compiled.artifact.compiled_xml))
    assert restored.outcome == "ready" and restored.document == compiled.artifact.document, restored
    # The working directory is the project: its entry and its acceptance.
    (Path.cwd() / PROJECT_ENTRY_PATH).write_text(compiled.artifact.compiled_xml, encoding="utf-8")
    acceptance_path = Path("acceptance/build.json")
    acceptance_path.parent.mkdir()
    expectation = {"kind": "exact_count", "subject": {"kind": "product", "product": "rows"}, "count": 2}
    acceptance = json.dumps({"version": "5.0", "expectations": [expectation]})
    acceptance_path.write_text(acceptance, encoding="utf-8")
    project = create_authoring_application(workspace_root=Path.cwd(), descriptor_path=PROJECT_ENTRY_PATH)
    assert project.descriptor_excerpt(limit=0).outcome == "rejected"
    assert project.descriptor_excerpt(limit=1).text == compiled.artifact.compiled_xml[:1]
    built = project.build()
    assert isinstance(built, ReadyBuild), built
    assert not built.coverage.has_gaps, built.coverage
    assert built.artifact.ce_version == version
    assert sorted(item.path.as_posix() for item in built.artifact.files) == sorted(
        [PROJECT_ENTRY_PATH.as_posix(), acceptance_path.as_posix()]
    )
    assert built.evidence[0].count == 2 and built.evidence[0].rows == ({"id": 1}, {"id": 2})

    # The other two outcomes of Build: an open coverage gap, and an acceptance that checks nothing.
    entry_path = Path.cwd() / PROJECT_ENTRY_PATH
    entry_path.write_text(compiled.artifact.compiled_xml.replace(' rngSeed="7"', ""), encoding="utf-8")
    gapped = create_authoring_application(workspace_root=Path.cwd(), descriptor_path=PROJECT_ENTRY_PATH).build()
    assert isinstance(gapped, ReadyWithGapsBuild) and gapped.coverage.open_gaps, gapped
    entry_path.write_text(compiled.artifact.compiled_xml.replace('count="2"', 'count="{1 + 1}"'), encoding="utf-8")
    acceptance_path.write_text('{"version": "5.0", "expectations": []}', encoding="utf-8")
    unchecked = create_authoring_application(workspace_root=Path.cwd(), descriptor_path=PROJECT_ENTRY_PATH).build()
    assert isinstance(unchecked, RejectedBuild), unchecked
    assert [str(item.code) for item in unchecked.diagnostics] == ["missing_expectation"], unchecked
    entry_path.write_text(compiled.artifact.compiled_xml, encoding="utf-8")
    acceptance_path.write_text(acceptance, encoding="utf-8")

    invalid = '<setup><generate count="1"/></setup>'
    lint = application.lint(LintRequest(xml=invalid))
    assert not lint.ok and any(item.code == "I605" for item in lint.diagnostics), lint
    failed = application.dry_run(RunRequest(xml='<setup><generate name="rows" source="missing.csv"/></setup>'))
    assert not failed.ok and failed.diagnostics and not failed.products, failed
    (Path.cwd() / "rows.csv").write_text("id|name\n1|inside\n2|second\n", encoding="utf-8")
    sourced = application.dry_run(
        RunRequest(xml=('<setup rngSeed="7"><generate name="rows" source="rows.csv" distribution="ordered"/></setup>'))
    )
    assert sourced.ok and sourced.products[0].count == 2, sourced
    assert sourced.products[0].rows[0] == {"id": "1", "name": "inside"}
    spawned = application.dry_run(
        RunRequest(
            xml=(
                '<setup rngSeed="7"><generate name="rows" count="1">'
                '<key name="pid" script="os.getpid()"/></generate></setup>'
            )
        )
    )
    assert spawned.ok and spawned.products[0].rows[0]["pid"] != os.getpid(), spawned

    assert "demo-condition" in set(demo_names())
    assert b"<setup" in demo_root().joinpath("demo-condition/datamimic.xml").read_bytes()
    assert "demo-condition" in cli("demo", "list")
    reported = json.loads(cli("authoring", "version"))
    assert reported["ce_version"] == version and reported["build_protocol"] == "5.0", reported
    assert reported["python_version"] == platform.python_version(), reported
    assert "commit" in reported, reported
    assert json.loads(cli("authoring", "schema", "--name", "build_request_v5")) == schemas["build_request_v5"]
    assert (
        json.loads(cli("authoring", "schema", "--name", "field_references_result_v1"))
        == schemas["field_references_result_v1"]
    )
    assert json.loads(cli("authoring", "capabilities", "--full")) == capabilities
    assert json.loads(cli("authoring", "reference"))["topic"] == "overview"
    # The CLI exits 0 for ready, 3 for ready_with_gaps and 1 for rejected. rows.csv above is a data file that this
    # project never reads, so its Build is ready_with_gaps; a copy without it is ready.
    clean = Path(tempfile.mkdtemp(prefix="datamimic-installed-clean-"))
    for path in (PROJECT_ENTRY_PATH, acceptance_path):
        (clean / path).parent.mkdir(exist_ok=True)
        (clean / path).write_text((Path.cwd() / path).read_text(encoding="utf-8"), encoding="utf-8")
    cli_built = json.loads(cli("authoring", "build", str(clean)))
    assert cli_built["outcome"] == "ready" and cli_built["evidence"][0]["count"] == 2, cli_built
    started = Path(tempfile.mkdtemp(prefix="datamimic-installed-init-")) / "starter"
    assert json.loads(cli("authoring", "init", str(started)))["outcome"] == "written"
    assert json.loads(cli("authoring", "build", str(started)))["outcome"] == "ready"
    cli_gaps = json.loads(cli("authoring", "build", str(Path.cwd()), status=3))
    assert cli_gaps["outcome"] == "ready_with_gaps", cli_gaps
    assert cli_gaps["coverage"]["unread_data_files"] == ["rows.csv"], cli_gaps
    (clean / acceptance_path).write_text('{"version": "bogus"}', encoding="utf-8")
    assert json.loads(cli("authoring", "build", str(clean), status=1))["outcome"] == "rejected"
    assert not json.loads(cli("authoring", "lint", "-", stdin=invalid, status=1))["ok"]
    reserved_token = (
        '<setup rngSeed="7"><generate name="rows" count="1"><key name="value" script="__import__"/></generate></setup>'
    )
    lint = json.loads(cli("authoring", "lint", "-", stdin=reserved_token, status=1))
    assert any(
        item["rule"] == "DM314" and "Scripts have no __import__" in item["remediation"] for item in lint["diagnostics"]
    ), lint
    used = probe(TRANSPORT_PROBE)
    assert used["schemas"] == len(schemas) and used["capabilities"] and used["references"], used
    assert used["compiled"] == "ready" and not used["lint_ok"] and used["dry_run_ok"], used
    # rows.csv is a data file that this project never reads.
    assert used["build"] == "ready_with_gaps", used
    assert not used["transport_loaded"], f"an authoring use loaded a transport: {used['transport_loaded']}"
    mcp_tools = asyncio.run(asyncio.wait_for(check_mcp(schemas), timeout=120)) if with_mcp else 0
    print(
        json.dumps(
            {
                "version": version,
                "python": platform.python_version(),
                "package": str(origin),
                "schemas": len(schemas),
                "rows": 2,
                "real_child": True,
                "stdlib": stdlib,
                "mcp_tools": mcp_tools,
            }
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mcp", action="store_true", help="also exercise the installed MCP console over stdio")
    arguments = parser.parse_args()
    checkout = Path(__file__).resolve().parents[1]
    assert sys.flags.isolated, "run this probe with python -I"
    os.environ.pop("PYTHONPATH", None)
    launched = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="datamimic-installed-check-") as directory:
        os.chdir(directory)
        try:
            assert not Path.cwd().is_relative_to(checkout)
            check_installed(arguments.mcp, checkout)
        finally:
            # Windows cannot remove the working directory of a running process.
            os.chdir(launched)


if __name__ == "__main__":
    main()
