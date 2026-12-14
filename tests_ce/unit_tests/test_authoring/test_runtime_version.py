# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""#693: every version result names the Python version and an explicit commit, null when unknown."""

import json
import platform
from importlib import metadata
from io import BytesIO
from pathlib import Path

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.application import use_cases
from datamimic_ce.authoring.domain.capabilities import GitRuntimeVersion, RuntimeVersion

_SHA = "0123456789abcdef0123456789abcdef01234567"
_SHA256 = "a" * 64


class _BoundedMetadata(BytesIO):
    def read(self, size: int = -1) -> bytes:
        assert size == 64 * 1024 + 1
        return super().read(size)


class _File:
    def __init__(self, name: str, data: bytes) -> None:
        self.name = name
        self._data = data

    def locate(self) -> "_File":
        return self

    def open(self, mode: str) -> BytesIO:
        assert mode == "rb"
        return _BoundedMetadata(self._data)


class _Distribution:
    version = "9.9.9"

    def __init__(self, direct_url: bytes | None) -> None:
        # A wheel from an index has other metadata files but no direct_url.json.
        self.files = [_File("RECORD", b"x")] + ([] if direct_url is None else [_File("direct_url.json", direct_url)])


def _version(monkeypatch: pytest.MonkeyPatch, direct_url: str | bytes | None) -> RuntimeVersion:
    data = direct_url.encode() if isinstance(direct_url, str) else direct_url
    monkeypatch.setattr(metadata, "distribution", lambda name: _Distribution(data))
    monkeypatch.setattr(use_cases, "open", lambda location, mode: location.open(mode), raising=False)
    return create_authoring_application().version()


def _direct_url(url: str | None = None, **extra: object) -> str:
    return json.dumps({"url": url, **extra})


@pytest.mark.parametrize(
    ("direct_url", "commit"),
    [
        (f'{{"url": "https://x/y.git", "vcs_info": {{"vcs": "git", "commit_id": "{_SHA}"}}}}', _SHA),
        (f'{{"vcs_info": {{"vcs": "git", "commit_id": "{_SHA256}"}}}}', _SHA256),
        (f'{{"vcs_info": {{"vcs": "git", "commit_id": "{_SHA}"}}, "dir_info": {{"editable": true}}}}', _SHA),
        ('{"url": "file:///src", "dir_info": {"editable": true}}', None),  # no git metadata in the checkout
        ('{"url": "https://x/y.git", "vcs_info": {"vcs": "hg", "commit_id": "' + _SHA + '"}}', None),
        ('{"vcs_info": {"vcs": "git"}}', None),  # no commit recorded: never guessed
        ('{"vcs_info": {"vcs": "git", "commit_id": ""}}', None),
        ('{"vcs_info": {"vcs": "git", "commit_id": 7}}', None),
        ('{"vcs_info": {"vcs": "git", "commit_id": "not-a-commit"}}', None),
        ('{"vcs_info": "git"}', None),
        ("[]", None),
        ("not json", None),
        (None, None),  # a wheel from an index has no direct_url.json
    ],
)
def test_the_commit_is_named_only_for_a_git_install_that_records_one(
    monkeypatch: pytest.MonkeyPatch, direct_url: str | None, commit: str | None
) -> None:
    reported = _version(monkeypatch, direct_url)

    assert reported.ce_version == "9.9.9"
    assert reported.python_version == platform.python_version()
    assert reported.build_protocol == "5.0"
    assert "commit" in reported.model_dump()  # the key is always present, with null when unknown
    if commit is None:
        assert type(reported) is RuntimeVersion and reported.commit is None
    else:
        assert isinstance(reported, GitRuntimeVersion) and reported.commit == commit


@pytest.mark.parametrize(
    "direct_url",
    [
        b"\xff\xfe{}",  # not UTF-8 at all (#704)
        b'{"vcs_info": {"vcs": "git", "commit_id": "0123456789abcdef0123456789abcdef01234567"}, "note": "\xff"}',
    ],
)
def test_a_direct_url_that_is_not_utf8_gives_no_commit_and_no_error(
    monkeypatch: pytest.MonkeyPatch, direct_url: bytes
) -> None:
    reported = _version(monkeypatch, direct_url)

    assert reported.ce_version == "9.9.9" and reported.commit is None


def test_a_malformed_editable_url_gives_no_commit_and_no_error(monkeypatch: pytest.MonkeyPatch) -> None:
    reported = _version(monkeypatch, _direct_url("file://[", dir_info={"editable": True}))

    assert reported.ce_version == "9.9.9" and reported.commit is None


def test_an_oversized_direct_url_names_no_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    direct_url = json.dumps({"vcs_info": {"vcs": "git", "commit_id": _SHA}}) + " " * 70000

    reported = _version(monkeypatch, direct_url)

    assert reported.ce_version == "9.9.9" and reported.commit is None


def test_an_unreadable_direct_url_names_no_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    class _UnreadableFile(_File):
        def open(self, mode: str) -> BytesIO:
            raise OSError("unreadable metadata")

    class _UnreadableDistribution(_Distribution):
        def __init__(self) -> None:
            super().__init__(json.dumps({"vcs_info": {"vcs": "git", "commit_id": _SHA}}).encode())
            self.files = (_UnreadableFile("direct_url.json", b""),)

    monkeypatch.setattr(metadata, "distribution", lambda name: _UnreadableDistribution())
    monkeypatch.setattr(use_cases, "open", lambda location, mode: location.open(mode), raising=False)

    reported = create_authoring_application().version()

    assert reported.ce_version == "9.9.9" and reported.commit is None


def test_a_missing_distribution_gives_an_unknown_version_and_no_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(name: str) -> metadata.Distribution:
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(metadata, "distribution", missing)

    reported = create_authoring_application().version()

    assert reported.ce_version == "unknown" and reported.commit is None


def test_an_editable_checkout_names_the_commit_in_its_git_head(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_dir = tmp_path / ".git"
    (git_dir / "refs" / "heads").mkdir(parents=True)
    (git_dir / "HEAD").write_text("ref: refs/heads/development\n", encoding="utf-8")
    (git_dir / "refs" / "heads" / "development").write_text(_SHA + "\n", encoding="utf-8")

    reported = _version(monkeypatch, _direct_url(tmp_path.as_uri(), dir_info={"editable": True}))

    assert reported.commit == _SHA


def test_an_editable_worktree_follows_the_gitdir_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    real_git = tmp_path / "real-git"
    real_git.mkdir()
    (real_git / "HEAD").write_text(_SHA, encoding="utf-8")
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".git").write_text(f"gitdir: {real_git.as_posix()}\n", encoding="utf-8")

    reported = _version(monkeypatch, _direct_url(checkout.as_uri(), dir_info={"editable": True}))

    assert reported.commit == _SHA


@pytest.mark.parametrize("packed", [False, True])
def test_a_linked_worktree_resolves_its_branch_ref_through_commondir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, packed: bool
) -> None:
    common = tmp_path / "common-git"
    (common / "refs" / "heads").mkdir(parents=True)
    worktree_git = tmp_path / "worktree-git"
    worktree_git.mkdir()
    (worktree_git / "HEAD").write_text("ref: refs/heads/topic\n", encoding="utf-8")
    (worktree_git / "commondir").write_text("../common-git\n", encoding="utf-8")
    if packed:
        (common / "packed-refs").write_text(
            f"# pack-refs with: peeled fully-peeled\n{_SHA} refs/heads/topic\n", encoding="utf-8"
        )
    else:
        (common / "refs" / "heads" / "topic").write_text(_SHA + "\n", encoding="utf-8")
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".git").write_text(f"gitdir: {worktree_git.as_posix()}\n", encoding="utf-8")

    reported = _version(monkeypatch, _direct_url(checkout.as_uri(), dir_info={"editable": True}))

    assert reported.commit == _SHA


def test_a_linked_worktree_without_a_common_ref_gives_no_commit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    worktree_git = tmp_path / "worktree-git"
    worktree_git.mkdir()
    (worktree_git / "HEAD").write_text("ref: refs/heads/topic\n", encoding="utf-8")
    (worktree_git / "commondir").write_text("../absent-git\n", encoding="utf-8")
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".git").write_text(f"gitdir: {worktree_git.as_posix()}\n", encoding="utf-8")

    reported = _version(monkeypatch, _direct_url(checkout.as_uri(), dir_info={"editable": True}))

    assert reported.commit is None


def test_an_editable_checkout_uses_packed_refs_when_the_ref_file_is_gone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text("ref: refs/heads/main", encoding="utf-8")
    (git_dir / "packed-refs").write_text(
        f"# pack-refs with: peeled fully-peeled\n{_SHA} refs/heads/main\n", encoding="utf-8"
    )

    reported = _version(monkeypatch, _direct_url(tmp_path.as_uri(), dir_info={"editable": True}))

    assert reported.commit == _SHA


@pytest.mark.parametrize(
    "head", ["ref: ../outside", "ref: refs/../../outside", "ref: refs/heads/missing", "not-a-commit"]
)
def test_an_untrustworthy_checkout_gives_no_commit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, head: str) -> None:
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text(head, encoding="utf-8")

    reported = _version(monkeypatch, _direct_url(tmp_path.as_uri(), dir_info={"editable": True}))

    assert reported.commit is None


def test_an_oversized_git_file_names_no_commit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text("0" * 70000, encoding="utf-8")

    reported = _version(monkeypatch, _direct_url(tmp_path.as_uri(), dir_info={"editable": True}))

    assert reported.commit is None


def test_a_non_editable_file_url_is_not_treated_as_a_checkout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text(_SHA, encoding="utf-8")

    reported = _version(monkeypatch, _direct_url(tmp_path.as_uri()))

    assert reported.commit is None
