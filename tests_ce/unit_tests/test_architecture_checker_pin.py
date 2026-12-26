"""Exercise the CI entry point without installing ArchKeel."""

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Exercises the Ubuntu Bash/Make workflow")

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = Path("architecture")
ALTERNATE_REVISION = "a" * 40
ALTERNATE_VERSION = "5.0.0.dev999+gaaaaaaaaa"


def _verdict(status="PASS", code=0, **changes):
    return json.dumps(
        {
            "command": "validate",
            "outcome": "verdict",
            "status": status,
            "exit_code": code,
            "frame": {"contract_digest": "1" * 64, "status": status, "rules": {"example": ["kind", status]}},
            "core": {"code_digest": "2" * 64},
            "rule_verdicts": [{"rule": "example", "status": status}],
            **changes,
        }
    )


# Budget for the stub receipts: the pinned revision is the one the test passes to make.
BUDGET = {
    "archkeel_revision": ALTERNATE_REVISION,
    "core_code_digest": "2" * 64,
    "rules": {"example": {"status": "CONDITIONAL_PASS", "reason": "test"}},
}


@pytest.mark.parametrize(
    ("receipt", "code", "success"),
    [
        (_verdict(), 0, True),
        (_verdict("CONDITIONAL_PASS"), 0, True),
        (_verdict("FAIL", 1), 1, False),
        (_verdict("UNKNOWN", 3), 3, False),
        ('{"outcome":"command_refused","exit_code":2}', 2, False),
        ('{"outcome":"delivery_failed","exit_code":2}', 2, False),
        ("", 0, False),
        ("{", 0, False),
        ("{}", 0, False),
        (_verdict("FAIL", 1), 0, False),
        (_verdict("UNKNOWN"), 0, False),
        (_verdict(code=1), 0, False),
        (_verdict(command="discover"), 0, False),
        (_verdict(outcome="command_refused"), 0, False),
        (_verdict(frame={"status": "FAIL", "contract_digest": "1" * 64}), 0, False),
        (_verdict(core={}), 0, False),
        (_verdict(core={"code_digest": True}), 0, False),
        (_verdict(frame={"status": "PASS", "contract_digest": " "}), 0, False),
        (_verdict(rule_verdicts="missing"), 0, False),
        (_verdict(rule_verdicts=[]), 0, False),
        (_verdict(), 1, False),
    ],
)
@pytest.mark.parametrize("install_fails", [False, True])
def test_ci_requires_a_receipt_and_preserves_native_outcome(tmp_path, receipt, code, success, install_fails):
    shutil.copyfile(ROOT / "Makefile", tmp_path / "Makefile")
    (tmp_path / "script").mkdir()
    shutil.copyfile(ROOT / "script/check_architecture_budget.py", tmp_path / "script/check_architecture_budget.py")
    (tmp_path / "architecture-budget.json").write_text(json.dumps(BUDGET))
    (tmp_path / "datamimic_ce").mkdir()
    (tmp_path / EVIDENCE_DIR).mkdir()
    (tmp_path / EVIDENCE_DIR / "validation.json").write_text(_verdict())
    stub = tmp_path / "uv"
    stub.write_text(
        f"#!{sys.executable}\n"
        + textwrap.dedent(
            """\
            import json
            import os
            import sys
            from pathlib import Path

            with Path("calls.jsonl").open("a") as calls:
                calls.write(json.dumps(sys.argv[1:]) + "\\n")
            if sys.argv[1:2] == ["venv"]:
                bin_dir = Path(sys.argv[-1]) / "bin"
                bin_dir.mkdir(parents=True, exist_ok=True)
                (bin_dir / "archkeel").symlink_to(Path(__file__).resolve())
                sys.exit(0)
            if sys.argv[1:3] == ["pip", "install"]:
                Path("requirements.txt").write_text(sys.stdin.read())
                sys.exit(int(os.environ["INSTALL_EXIT"]))
            if os.environ["NATIVE_RECEIPT"]:
                print(os.environ["NATIVE_RECEIPT"])
            sys.exit(int(os.environ["NATIVE_EXIT"]))
            """
        ),
        encoding="utf-8",
    )
    stub.chmod(0o755)
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@invalid", "commit", "--allow-empty", "-m", "test"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    workflow = (ROOT / ".github/workflows/main.yml").read_text(encoding="utf-8")
    step = workflow.split("      - name: Validate architecture contract\n", 1)[1]
    command = textwrap.dedent(step.split("        run: |\n", 1)[1].split("      - name:", 1)[0])
    result = subprocess.run(
        ["bash", "-e", "-c", command],
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
            "MAKEFLAGS": f"ARCHKEEL_REVISION={ALTERNATE_REVISION} ARCHKEEL_VERSION={ALTERNATE_VERSION}",
            "GITHUB_BASE_REF": "",
            "HEAD_SHA": "b" * 40,
            "RUNNER_TEMP": str(tmp_path),
            "NATIVE_RECEIPT": receipt,
            "NATIVE_EXIT": str(code),
            "INSTALL_EXIT": str(int(install_fails)),
        },
        capture_output=True,
    )
    assert (result.returncode == 0) is (success and not install_fails), result.stderr
    calls = [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text().splitlines()]
    assert calls[0][:2] == ["venv", "--allow-existing"]
    args = calls[1]
    assert args[:2] == ["pip", "install"]
    assert "--no-index" in args
    assert "--no-build" in args
    assert "--require-hashes" in args
    assert args[args.index("--reinstall-package") + 1] == "archkeel"
    assert args[args.index("--find-links") + 1] == (
        "https://github.com/rapiddweller/archkeel/releases/expanded_assets/main-build"
    )
    assert (tmp_path / "requirements.txt").read_text().split() == [
        f"archkeel=={ALTERNATE_VERSION}",
        "--hash=sha256:c94cea3a04bd2f210dd7ae01da862747b88f14a28d68a2986378b8637f3ee5b6",
        "--hash=sha256:ee431204e1d75fd7d3e80b327f0765540ed560c5d6e3df12303d539363f7b4a1",
    ]
    output = tmp_path / EVIDENCE_DIR
    if install_fails:
        assert len(calls) == 2
        assert (output / "validation.json").read_text() == ""
        assert not (output / "source.txt").exists()
        return
    assert calls[2] == ["validate", "--json"]
    if not receipt:
        assert (output / "validation.json").read_text() == ""
        assert not (output / "source.txt").exists()
        return
    assert (output / "validation.json").read_text() == receipt + "\n"
    assert (output / "source.txt").read_text().splitlines() == [
        "head_sha=" + "b" * 40,
        f"scanned_sha={revision}",
        f"archkeel_version={ALTERNATE_VERSION}",
        f"archkeel_revision={ALTERNATE_REVISION}",
    ]
