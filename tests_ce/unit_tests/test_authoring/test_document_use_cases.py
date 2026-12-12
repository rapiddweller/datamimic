"""Public phases and hashes prove compilation, never execution."""

from hashlib import sha256
from pathlib import PurePosixPath

import pytest

from datamimic_ce.authoring.adapters.dm_json_codec import CeDmJsonCodec
from datamimic_ce.authoring.adapters.validator import CeDescriptorValidator
from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext
from datamimic_ce.authoring.application.schema import contract_schema
from datamimic_ce.authoring.application.use_cases import CompileDocumentUseCase, DecompileDocumentUseCase
from datamimic_ce.authoring.domain.diagnostics import AuthoringCodecDiagnosticCode, DiagnosticPhase
from datamimic_ce.authoring.domain.dm_json import DmJsonCodecError, DmJsonDocumentV1, DmJsonNodeV1
from datamimic_ce.authoring.domain.requests import AuthoringSchemaId, CompileDocumentRequest, DecompileDocumentRequest

_DESCRIPTOR_PATH = PurePosixPath("model.xml")


def validator(tmp_path, path=_DESCRIPTOR_PATH):
    return CeDescriptorValidator(AuthoringWorkspaceContext(tmp_path, path), profile_loader=lambda *_: {})


def test_compile_decompile_hashes_preserve_canonical_semantics(tmp_path):
    codec = CeDmJsonCodec()
    check = validator(tmp_path)
    xml = '<setup rngSeed="7"><generate name="rows" count="2"><key name="id" constant="1"/></generate></setup>'
    compiled = CompileDocumentUseCase(codec, check).execute(CompileDocumentRequest(document=codec.decompile(xml)))
    assert compiled.outcome == "ready"
    artifact = compiled.artifact
    assert artifact.xml_sha256 == sha256(artifact.compiled_xml.encode()).hexdigest()
    assert artifact.ce_version
    restored = DecompileDocumentUseCase(codec, check).execute(DecompileDocumentRequest(xml=xml))
    assert restored.outcome == "ready"
    assert restored.document == artifact.document
    assert restored.semantic_sha256 == artifact.semantic_sha256
    assert restored.canonical_xml_sha256 == artifact.xml_sha256
    assert restored.source_xml_sha256 != restored.canonical_xml_sha256
    assert list(tmp_path.iterdir()) == []


def test_canonical_hash_ignores_line_endings_of_the_source_xml(tmp_path):
    codec = CeDmJsonCodec()
    use_case = DecompileDocumentUseCase(codec, validator(tmp_path))
    lf = (
        '<setup rngSeed="7">\n    <generate name="rows" count="2">\n'
        '        <key name="id" constant="1"/>\n    </generate>\n</setup>\n'
    )
    crlf = lf.replace("\n", "\r\n")
    from_lf = use_case.execute(DecompileDocumentRequest(xml=lf))
    from_crlf = use_case.execute(DecompileDocumentRequest(xml=crlf))
    assert from_lf.outcome == from_crlf.outcome == "ready"
    assert from_crlf.canonical_xml_sha256 == from_lf.canonical_xml_sha256
    assert from_crlf.semantic_sha256 == from_lf.semantic_sha256
    assert from_crlf.source_xml_sha256 != from_lf.source_xml_sha256


def test_compile_codec_failure_and_parser_failure_have_distinct_phases(tmp_path):
    usecase = CompileDocumentUseCase(CeDmJsonCodec(), validator(tmp_path))
    unknown = DmJsonDocumentV1(root=DmJsonNodeV1(kind="setup", children=(DmJsonNodeV1(kind="unknown"),)))
    rejected = usecase.execute(CompileDocumentRequest(document=unknown))
    assert rejected.phase == DiagnosticPhase.COMPILE
    assert rejected.diagnostics[0].code == AuthoringCodecDiagnosticCode.COMPILE_INVALID
    assert rejected.diagnostics[0].path == ("root", "children", 0, "kind")
    missing = CeDmJsonCodec().decompile('<setup><generate count="2"/></setup>')
    invalid = usecase.execute(CompileDocumentRequest(document=missing))
    assert invalid.phase == DiagnosticPhase.XML
    assert any(item.code == "I605" for item in invalid.diagnostics)


def test_decompile_accepts_consecutive_comments_before_one_node(tmp_path):
    """Behavior change: before, two consecutive comments were refused by the codec."""
    codec = CeDmJsonCodec()
    use_case = DecompileDocumentUseCase(codec, validator(tmp_path))
    result = use_case.execute(
        DecompileDocumentRequest(xml='<setup><!--a--><!--b--><generate name="rows" count="2"/></setup>')
    )
    assert result.outcome == "ready"
    assert result.document.root.children[0].comment == "a | b"
    compiled = codec.compile(result.document)
    assert "<!--a | b-->" in compiled.xml
    assert codec.decompile(compiled.xml).root.children[0].comment == "a | b"


def test_decompile_accepts_consecutive_comments_before_the_root(tmp_path):
    codec = CeDmJsonCodec()
    result = DecompileDocumentUseCase(codec, validator(tmp_path)).execute(
        DecompileDocumentRequest(xml='<!--first--><!--second--><setup><generate name="rows" count="2"/></setup>')
    )
    assert result.outcome == "ready"
    assert result.document.root.comment == "first | second"


def test_decompile_names_the_missing_node_after_a_trailing_comment(tmp_path):
    result = DecompileDocumentUseCase(CeDmJsonCodec(), validator(tmp_path)).execute(
        DecompileDocumentRequest(xml="<setup><!-- only a note --></setup>")
    )
    assert result.outcome == "rejected"
    assert result.phase == DiagnosticPhase.DECOMPILE
    assert result.diagnostics[0].code == AuthoringCodecDiagnosticCode.DECOMPILE_UNSUPPORTED
    assert result.diagnostics[0].message != "XML comment must precede a descriptor node"
    assert "add a descriptor element after the comment" in result.diagnostics[0].message
    assert result.diagnostics[0].remediation == "Add a descriptor element after the comment, or remove the comment."


def test_decompile_still_rejects_a_blank_comment():
    with pytest.raises(DmJsonCodecError, match="Invalid XML comment") as error:
        CeDmJsonCodec().decompile('<setup><!--   --><generate name="rows" count="2"/></setup>')
    assert error.value.__cause__ is not None
    assert "must not be blank" in str(error.value.__cause__)


def test_compile_passes_bound_logical_descriptor_path(tmp_path):
    path = PurePosixPath("nested/input.xml")
    usecase = CompileDocumentUseCase(CeDmJsonCodec(), validator(tmp_path, path))
    document = CeDmJsonCodec().decompile("<setup/>")
    assert usecase.execute(CompileDocumentRequest(document=document, descriptor_path=path)).outcome == "ready"
    assert usecase.execute(CompileDocumentRequest(document=document)).phase == DiagnosticPhase.XML


def test_lint_schema_does_not_depend_on_dm_json_projection(monkeypatch):
    def unexpected_projection(*args):
        pytest.fail("A lint request must not load DM JSON variants")

    monkeypatch.setattr(CeDmJsonCodec, "project_document_schema", unexpected_projection)
    schema = contract_schema(CeDmJsonCodec(), AuthoringSchemaId.LINT_REQUEST)
    assert "descriptor_path" in schema["properties"]


def test_all_document_schemas_use_closed_live_variants():
    codec = CeDmJsonCodec()
    for schema_id in (
        AuthoringSchemaId.DM_JSON_DOCUMENT_V1,
        AuthoringSchemaId.DM_JSON_NODE_V1,
        AuthoringSchemaId.COMPILE_DOCUMENT_REQUEST,
        AuthoringSchemaId.COMPILE_DOCUMENT_RESULT,
        AuthoringSchemaId.DECOMPILE_DOCUMENT_RESULT,
    ):
        schema = contract_schema(codec, schema_id)
        variants = schema["$defs"]["DmJsonNodeV1"]
        assert variants["discriminator"]["propertyName"] == "kind"
        assert "setup" in variants["discriminator"]["mapping"]
        assert "kafka" not in variants["discriminator"]["mapping"]
        assert "root" not in schema.get("required", []) or schema["properties"]["root"]["$ref"].endswith("_SETUP")
    # A Build proves project files, so neither its request nor its results carry a DM JSON document.
    for schema_id in (
        AuthoringSchemaId.BUILD_REQUEST_V5,
        AuthoringSchemaId.READY_BUILD,
        AuthoringSchemaId.REJECTED_BUILD,
        AuthoringSchemaId.BUILD_RESULT,
    ):
        schema = contract_schema(codec, schema_id)
        assert "DmJsonNodeV1" not in schema.get("$defs", {})


def test_public_compile_and_build_property_diagnostics_omit_input_values(tmp_path):
    from datamimic_ce.authoring import create_authoring_application
    from tests_ce.authoring_project import build_project

    application = create_authoring_application(workspace_root=tmp_path)
    secret = "SENSITIVE_SENTINEL=/private/host/credential"
    document = DmJsonDocumentV1(root=DmJsonNodeV1(kind="setup", properties={"num_process": secret}))
    compiled = application.compile_document(CompileDocumentRequest(document=document))
    assert compiled.outcome == "rejected"
    assert compiled.phase is DiagnosticPhase.COMPILE
    diagnostic = compiled.diagnostics[0]
    assert diagnostic.path == ("root", "properties", "num_process")
    assert diagnostic.expected["validation_error_types"]
    # Build reads the persisted entry, so the same value is refused by the XML parser instead of the codec.
    built = build_project(tmp_path, f'<setup numProcess="{secret}"/>')
    assert built.outcome == "rejected"
    assert built.phase is DiagnosticPhase.XML
    # The named rule comes first; the parser refusal still names the attribute.
    [parser] = [item for item in built.diagnostics if item.code == "I605" and item.rule is None]
    assert parser.path == ("descriptor", "datamimic.xml", "setup", "line", 1, "numProcess")
    assert parser.location is not None and parser.location.line == 1
    for result, finding in ((compiled, diagnostic), (built, parser)):
        assert secret not in result.model_dump_json()
        assert "input_value" not in result.model_dump_json()
        assert finding.actual is None
        assert finding.remediation
