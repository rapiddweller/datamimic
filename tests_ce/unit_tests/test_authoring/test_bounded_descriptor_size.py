"""The bounded XML limit is a structured application result in both editions."""

import json
from hashlib import sha256
from pathlib import Path

import pytest
from typer.testing import CliRunner

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.contracts import PROJECT_ENTRY_PATH, CompileDocumentRequest, DmJsonDocumentV1, RunRequest
from datamimic_ce.interfaces.cli.authoring import app
from tests_ce.authoring_project import write_project


def oversized_document() -> DmJsonDocumentV1:
    return DmJsonDocumentV1.model_validate(
        {
            "root": {
                "kind": "setup",
                "properties": {"rng_seed": 7},
                "children": [
                    {
                        "kind": "generate",
                        "properties": {"name": "rows", "count": 1},
                        "children": [
                            {
                                "kind": "key",
                                "properties": {"name": "text", "constant": "x" * 1_000_000},
                            }
                        ],
                    }
                ],
            },
        }
    )


def application(root: Path):
    return create_authoring_application(workspace_root=root)


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_build_rejects_an_oversized_entry_without_echoing_the_document(tmp_path: Path, newline: str) -> None:
    write_project(tmp_path, oversized_document())
    entry = tmp_path / PROJECT_ENTRY_PATH
    xml = entry.read_text(encoding="utf-8").replace("xxx", "éxx", 1).replace("\n", newline)
    entry.write_bytes(xml.encode("utf-8"))
    result = application(tmp_path).build()
    assert result.outcome == "rejected"
    assert result.phase.value == "policy"
    diagnostic = result.diagnostics[0]
    assert diagnostic.code == "limit"
    assert diagnostic.path == ("descriptor", PROJECT_ENTRY_PATH.as_posix())
    assert diagnostic.expected == 1_000_000
    assert diagnostic.actual == len(entry.read_bytes().decode("utf-8")) == len(xml)
    assert diagnostic.actual != len(entry.read_bytes())
    if newline == "\r\n":
        assert diagnostic.actual != len(entry.read_text(encoding="utf-8"))
    assert diagnostic.remediation
    assert "x" * 200 not in result.model_dump_json()


@pytest.mark.parametrize("dry", [True, False])
def test_raw_xml_limit_is_a_structured_failure(tmp_path: Path, dry: bool) -> None:
    authoring = application(tmp_path)
    compiled = authoring.compile_document(CompileDocumentRequest(document=oversized_document()))
    assert compiled.outcome == "ready"
    request = RunRequest(xml=compiled.artifact.compiled_xml)
    result = authoring.dry_run(request) if dry else authoring.run(request)
    assert not result.ok
    assert result.diagnostics[0].code == "limit"
    assert result.diagnostics[0].path == ("xml",)
    assert "x" * 200 not in result.model_dump_json()


def test_cli_build_returns_rejected_json_for_oversized_xml(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(write_project(tmp_path, oversized_document()))
    result = CliRunner().invoke(app, ["build"])
    assert result.exit_code == 1
    rejection = json.loads(result.stdout)
    assert rejection["outcome"] == "rejected"
    assert rejection["diagnostics"][0]["code"] == "limit"
    assert "x" * 200 not in result.stdout


@pytest.mark.parametrize(
    ("line", "offset", "limit"),
    [
        (0, None, 1),
        (10**30, None, 1),
        (1, -1, 1),
        (1, 0, 0),
        (1, 0, 8001),
        (True, None, 1),
        (1, False, 1),
        (1, 0, True),
    ],
)
def test_descriptor_excerpt_rejects_invalid_positions_and_lengths(
    tmp_path: Path, line: int, offset: int | None, limit: int
) -> None:
    (tmp_path / "model.xml").write_text("<setup/>", encoding="utf-8")
    result = application(tmp_path).descriptor_excerpt(start_line=line, offset=offset, limit=limit)
    assert result.outcome == "rejected"
    assert result.text is None and result.next_offset is None and result.revision is None


def test_descriptor_excerpt_pages_by_character_at_the_limit(tmp_path: Path) -> None:
    xml = "<setup>\r\n" + "é" * 8000 + "</setup>"
    (tmp_path / "model.xml").write_bytes(xml.encode())
    authoring = application(tmp_path)
    page = authoring.descriptor_excerpt(start_line=2, limit=8000)
    assert page.text == "é" * 8000 and page.next_offset == len(xml) - len("</setup>")
    tail = authoring.descriptor_excerpt(offset=page.next_offset)
    assert tail.text == "</setup>" and tail.next_offset is None
    assert page.revision == tail.revision == sha256(xml.encode()).hexdigest()
