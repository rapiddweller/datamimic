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


@pytest.mark.parametrize(
    ("outcome", "status", "code"),
    [
        ("verdict", "PASS", 0),
        ("verdict", "CONDITIONAL_PASS", 0),
        ("verdict", "FAIL", 1),
        ("command_refused", None, 2),
        ("delivery_failed", None, 2),
        ("verdict", "UNKNOWN", 3),
        (None, None, 0),
    ],
)
def test_ci_requires_a_receipt_and_preserves_native_outcome(tmp_path, outcome, status, code):
    shutil.copyfile(ROOT / "Makefile", tmp_path / "Makefile")
    (tmp_path / "datamimic_ce").mkdir()
    receipt = json.dumps({"outcome": outcome, "status": status, "exit_code": code}) if outcome else ""
    stub = tmp_path / "uvx"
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
            "MAKEFLAGS": f"ARCHKEEL_REVISION={ALTERNATE_REVISION}",
            "HEAD_SHA": "b" * 40,
            "RUNNER_TEMP": str(tmp_path),
            "NATIVE_RECEIPT": receipt,
            "NATIVE_EXIT": str(code),
        },
        capture_output=True,
    )
    assert (result.returncode == 0) is (bool(outcome) and code == 0), result.stderr
    args = json.loads((tmp_path / "calls.jsonl").read_text())
    assert args[args.index("--from") + 1] == f"git+https://github.com/rapiddweller/archkeel@{ALTERNATE_REVISION}"
    assert args[-3:] == ["archkeel", "validate", "--json"]
    output = tmp_path / EVIDENCE_DIR
    if outcome is None:
        assert (output / "validation.json").read_text() == ""
        assert not (output / "source.txt").exists()
        return
    assert (output / "validation.json").read_text() == receipt + "\n"
    assert (output / "source.txt").read_text().splitlines() == [
        "head_sha=" + "b" * 40,
        f"scanned_sha={revision}",
        f"archkeel_revision={ALTERNATE_REVISION}",
    ]
