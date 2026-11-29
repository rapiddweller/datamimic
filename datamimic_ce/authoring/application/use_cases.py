# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Compile and decompile through the same descriptor contract, and read runtime provenance."""

import contextlib
import platform
import re
from hashlib import sha256
from importlib import metadata
from pathlib import Path
from typing import TypedDict
from urllib.parse import urlparse
from urllib.request import url2pathname

from pydantic import BaseModel, ValidationError

from datamimic_ce.authoring.domain.capabilities import GitRuntimeVersion, RuntimeVersion
from datamimic_ce.authoring.domain.diagnostics import AuthoringCodecDiagnosticCode, Diagnostic, DiagnosticPhase
from datamimic_ce.authoring.domain.dm_json import DmJsonCodecError, DmJsonDocumentV1
from datamimic_ce.authoring.domain.document_identity import semantic_fingerprint
from datamimic_ce.authoring.domain.requests import (
    BUILD_PROTOCOL,
    CompiledDocumentArtifact,
    CompileDocumentRequest,
    CompileDocumentResult,
    DecompileDocumentRequest,
    DecompileDocumentResult,
    ReadyCompileDocument,
    ReadyDecompileDocument,
    RejectedCompileDocument,
    RejectedDecompileDocument,
)
from datamimic_ce.authoring.ports import DescriptorValidator, DmJsonDescriptorContract


# Copy in adapters/project_runner._ce_version: adapters may not import the application, the domain does no IO.
def installed_ce_version() -> str:
    """The version the installed datamimic-ce metadata names, or "unknown" when it names none.

    Found metadata can lack a version: a setuptools build in a checkout on sys.path rewrites its
    datamimic_ce.egg-info, and while PKG-INFO is empty Python (3.11 to 3.14) reports the version as None.
    """
    try:
        version = metadata.version("datamimic-ce")
    except metadata.PackageNotFoundError:
        return "unknown"
    return version or "unknown"


class _VcsInfo(BaseModel):
    vcs: str
    commit_id: str | None = None


class _DirInfo(BaseModel):
    editable: bool | None = None


class _DirectUrl(BaseModel):
    """The part of PEP 610 `direct_url.json` that can name a source commit."""

    url: str | None = None
    vcs_info: _VcsInfo | None = None
    dir_info: _DirInfo | None = None


_COMMIT_ID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_REF_NAME = re.compile(r"refs/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*")
_MAX_DIRECT_URL_BYTES = 64 * 1024
_MAX_GIT_FILE_BYTES = 64 * 1024


def _read_bounded(path: Path, limit: int) -> str | None:
    """Read one small metadata file; an oversized, unreadable or non-UTF-8 file names no commit."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(limit + 1)
    except OSError:
        return None
    if len(raw) > limit:
        return None
    try:
        return raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None


def _ref_commit(directories: tuple[Path, ...], ref: str) -> str | None:
    """Resolve one validated ref from the common git directory, then the worktree directory."""
    for directory in directories:
        loose = _read_bounded(directory / ref, _MAX_GIT_FILE_BYTES)
        if loose is not None and _COMMIT_ID.fullmatch(loose):
            return loose
        packed = _read_bounded(directory / "packed-refs", _MAX_GIT_FILE_BYTES)
        for line in (packed or "").splitlines():
            parts = line.split(" ", 1)
            if len(parts) == 2 and parts[1] == ref and _COMMIT_ID.fullmatch(parts[0]):
                return parts[0]
    return None


def _commit_from_checkout(url: str) -> str | None:
    """Read the commit of an editable checkout from its git metadata, without starting a process."""
    try:
        parsed = urlparse(url)
        if parsed.scheme != "file" or parsed.netloc not in ("", "localhost"):
            return None
        root = Path(url2pathname(parsed.path))
        git_dir = root / ".git"
        if git_dir.is_file():
            text = _read_bounded(git_dir, _MAX_GIT_FILE_BYTES)
            prefix = "gitdir: "
            if text is None or not text.startswith(prefix):
                return None
            candidate = Path(text[len(prefix) :].strip())
            git_dir = candidate if candidate.is_absolute() else root / candidate
        head = _read_bounded(git_dir / "HEAD", _MAX_GIT_FILE_BYTES)
        if head is None:
            return None
        if not head.startswith("ref: "):
            return head if _COMMIT_ID.fullmatch(head) else None
        ref = head[len("ref: ") :].strip()
        if not _REF_NAME.fullmatch(ref) or ".." in ref.split("/"):
            return None
        directories: tuple[Path, ...] = (git_dir,)
        common_text = _read_bounded(git_dir / "commondir", _MAX_GIT_FILE_BYTES)
        if common_text:
            common_candidate = Path(common_text)
            common = common_candidate if common_candidate.is_absolute() else git_dir / common_candidate
            if common != git_dir:
                directories = (common, git_dir)
        return _ref_commit(directories, ref)
    except (OSError, ValueError):
        return None


def _direct_url_bytes() -> bytes | None:
    """Read the installed distribution's PEP 610 record, if it has one."""
    try:
        files = metadata.distribution("datamimic-ce").files or ()
    except metadata.PackageNotFoundError:
        return None
    for file in files:
        if file.name == "direct_url.json":
            with contextlib.suppress(OSError):
                data = file.read_binary()
                return data if len(data) <= _MAX_DIRECT_URL_BYTES else None
    return None


def source_commit() -> str | None:
    """The commit the installed package came from, or None when no install record names one.

    A PEP 610 git install records the commit directly. An editable local checkout records its path
    instead; its git HEAD is read without a subprocess. Malformed, unreadable and absent records
    never raise: callers write an explicit null.
    """
    data = _direct_url_bytes()
    if data is None:
        return None
    try:
        direct_url = _DirectUrl.model_validate_json(data)
    except ValidationError:
        return None
    vcs = direct_url.vcs_info
    if vcs is not None and vcs.vcs == "git" and vcs.commit_id and _COMMIT_ID.fullmatch(vcs.commit_id):
        return vcs.commit_id
    if direct_url.dir_info is not None and direct_url.dir_info.editable and direct_url.url:
        return _commit_from_checkout(direct_url.url)
    return None


def runtime_version() -> RuntimeVersion:
    """The one provenance reader the version tool, Build, compile, decompile and the run record call.

    Metadata is read on each call: an editable checkout can legitimately name a different commit
    for an earlier artifact and a later run record.
    """
    facts = {
        "ce_version": installed_ce_version(),
        "python_version": platform.python_version(),
        "build_protocol": BUILD_PROTOCOL,
    }
    commit = source_commit()
    return RuntimeVersion(**facts, commit=commit) if commit is None else GitRuntimeVersion(**facts, commit=commit)


class _ArtifactProvenance(TypedDict):
    ce_version: str
    python_version: str
    commit: str | None


def _artifact_provenance() -> _ArtifactProvenance:
    """The artifact fields, kept in one shape so no artifact can forget one of them."""
    facts = runtime_version()
    return {"ce_version": facts.ce_version, "python_version": facts.python_version, "commit": facts.commit}


class CompileDocumentUseCase:
    """Compile and hard-validate one canonical agent-only descriptor document."""

    def __init__(self, contract: DmJsonDescriptorContract, validator: DescriptorValidator) -> None:
        self._contract = contract
        self._validator = validator

    def execute(self, request: CompileDocumentRequest) -> CompileDocumentResult:
        try:
            compilation = self._contract.compile(request.document)
        except DmJsonCodecError as error:
            return RejectedCompileDocument(
                phase=DiagnosticPhase.COMPILE,
                diagnostics=(
                    _codec_diagnostic(
                        error,
                        code=AuthoringCodecDiagnosticCode.COMPILE_INVALID,
                        phase=DiagnosticPhase.COMPILE,
                        remediation="Repair the DM JSON node at the reported path.",
                    ),
                ),
            )
        lint = self._validator.validate(
            compilation.xml,
            descriptor_path=request.descriptor_path,
        )
        if not lint.ok:
            return RejectedCompileDocument(
                phase=DiagnosticPhase.XML,
                diagnostics=lint.diagnostics,
            )
        return ReadyCompileDocument(
            artifact=_compiled_document_artifact(compilation.document, compilation.xml), diagnostics=lint.diagnostics
        )


class DecompileDocumentUseCase:
    """Validate and completely decompile XML; unsupported semantics fail closed."""

    def __init__(self, contract: DmJsonDescriptorContract, validator: DescriptorValidator) -> None:
        self._contract = contract
        self._validator = validator

    def execute(self, request: DecompileDocumentRequest) -> DecompileDocumentResult:
        lint = self._validator.validate(
            request.xml,
            descriptor_path=request.descriptor_path,
        )
        if not lint.ok:
            return RejectedDecompileDocument(
                phase=DiagnosticPhase.XML,
                diagnostics=lint.diagnostics,
            )
        try:
            document = self._contract.decompile(request.xml)
            canonical_xml = self._contract.compile(document).xml
        except DmJsonCodecError as error:
            return RejectedDecompileDocument(
                phase=DiagnosticPhase.DECOMPILE,
                diagnostics=(
                    _codec_diagnostic(
                        error,
                        code=AuthoringCodecDiagnosticCode.DECOMPILE_UNSUPPORTED,
                        phase=DiagnosticPhase.DECOMPILE,
                        remediation="Keep this XML human-managed or rewrite it using supported typed DM JSON nodes.",
                    ),
                ),
            )
        return ReadyDecompileDocument(
            document=document,
            source_xml_sha256=sha256(request.xml.encode("utf-8")).hexdigest(),
            canonical_xml_sha256=sha256(canonical_xml.encode("utf-8")).hexdigest(),
            semantic_sha256=semantic_fingerprint(document),
            **_artifact_provenance(),
            diagnostics=lint.diagnostics,
        )


def _codec_diagnostic(
    error: DmJsonCodecError,
    *,
    code: AuthoringCodecDiagnosticCode,
    phase: DiagnosticPhase,
    remediation: str,
) -> Diagnostic:
    """Preserve structured codec repair facts at the application boundary."""
    return Diagnostic(
        code=code,
        phase=phase,
        message=str(error),
        path=error.path,
        expected=error.expected,
        actual=error.actual,
        remediation=error.remediation or remediation,
    )


def _compiled_document_artifact(document: DmJsonDocumentV1, xml: str) -> CompiledDocumentArtifact:
    return CompiledDocumentArtifact(
        document=document,
        compiled_xml=xml,
        xml_sha256=sha256(xml.encode("utf-8")).hexdigest(),
        semantic_sha256=semantic_fingerprint(document),
        **_artifact_provenance(),
    )
