"""Build assurance reports actual IO requests, without source locations."""

from dataclasses import replace
from pathlib import Path

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.domain.requests import PROJECT_ENTRY_PATH, ReadyBuild, ReferenceRequest, ReferenceTopic
from tests_ce.authoring_project import build_project, write_project


def test_file_access_is_produced_by_real_bounded_run_and_does_not_leak_between_builds(tmp_path: Path) -> None:
    (tmp_path / "private-source.csv").write_text("id|label\n1|one\n2|two\n3|three\n")
    application = create_authoring_application(workspace_root=tmp_path, descriptor_path=PROJECT_ENTRY_PATH)
    write_project(
        tmp_path,
        '<setup rngSeed="7"><generate name="rows" source="private-source.csv" distribution="ordered">'
        '<key name="id" script="int(this.id)"/></generate></setup>',
        expectations=[{"kind": "exact_count", "subject": {"kind": "product", "product": "rows"}, "count": 3}],
    )
    result = application.build()
    assert isinstance(result, ReadyBuild), result
    assert result.evidence[0].count == 3
    assert [item.model_dump() for item in result.assurance.source_accesses] == [
        {"source_type": "file_csv", "requests": 1}
    ]
    (tmp_path / "private-source.csv").unlink()
    starter = application.reference(ReferenceRequest(topic=ReferenceTopic.ASSEMBLY, name="starter")).entries[0].starter
    write_project(tmp_path, starter.entry_xml, **starter.acceptance.model_dump())
    next_result = application.build()
    assert isinstance(next_result, ReadyBuild), next_result
    assert next_result.assurance.source_accesses == ()


def test_memstore_readback_reports_one_runtime_request(tmp_path: Path) -> None:
    application = create_authoring_application(workspace_root=tmp_path)
    example = application.reference(ReferenceRequest(topic=ReferenceTopic.EXAMPLES, name="memstore")).entries[0].project
    result = build_project(tmp_path, example.entry_xml, **example.acceptance.model_dump())
    assert isinstance(result, ReadyBuild), result
    assert [item.model_dump() for item in result.assurance.source_accesses] == [
        {"source_type": "memstore", "requests": 1}
    ]


def test_source_observation_scope_restores_nested_and_failed_reads(tmp_path: Path) -> None:
    import pytest

    from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceDeclaration
    from datamimic_ce.engine.io.api import GenerateSourceRequest, SourceAccessCapture, open_sources, read_rows

    (tmp_path / "source.csv").write_text("id\n1\n")
    scope = open_sources("source-evidence-test", lambda _: None, {})
    request = GenerateSourceRequest(
        declaration=SourceDeclaration("rows", None, None, None, None, None, 0, None, None),
        source="source.csv",
        descriptor_dir=tmp_path,
        name="rows",
        separator="|",
        source_scripted=False,
        where=None,
        selector=None,
        page=None,
        cyclic=False,
        targets=set(),
    )
    with SourceAccessCapture() as outer:
        read_rows(scope, request)
        with SourceAccessCapture() as inner:
            read_rows(scope, request)
            read_rows(scope, request)
        read_rows(scope, request)
    assert outer.snapshot() == (("file_csv", 2),)
    assert inner.snapshot() == (("file_csv", 2),)
    read_rows(scope, request)
    assert outer.snapshot() == (("file_csv", 2),)
    with pytest.raises(FileNotFoundError), SourceAccessCapture() as failed:
        read_rows(scope, replace(request, source="missing.csv"))
    assert failed.snapshot() == (("file_csv", 1),)
    with SourceAccessCapture() as clean:
        read_rows(scope, request)
    assert clean.snapshot() == (("file_csv", 1),)
