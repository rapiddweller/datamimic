"""Exercise CI checker provenance without installing or running ArchKeel."""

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
REPORT_DIR = Path("test-artifacts/architecture/ce-recursive-target")
ALTERNATE_REVISION = "a" * 40


def receipt(verdict, exit_code):
    return (
        json.dumps(
            {
                "command": "validate",
                "outcome": "verdict",
                "status": verdict,
                "exit_code": exit_code,
                "frame": {"rules": {"example": ["kind", verdict]}, "violations": {}},
            }
        )
        + "\n"
    )


def step_run(name):
    workflow = (ROOT / ".github/workflows/main.yml").read_text(encoding="utf-8")
    step = workflow.split(f"      - name: {name}\n", 1)[1].split("\n      - name:", 1)[0]
    script = step.split("        run: ", 1)[1]
    return textwrap.dedent(script[2:]) if script.startswith("|\n") else script.strip()


@pytest.fixture
def checker(tmp_path):
    shutil.copyfile(ROOT / "Makefile", tmp_path / "Makefile")
    (tmp_path / "datamimic_ce").mkdir()
    scripts = ("script/architecture_study/archkeel_status.py",)
    for name in scripts:
        path = Path(name)
        (tmp_path / path.parent).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, tmp_path / path)
    shutil.copyfile(ROOT / "architecture-contract.json", tmp_path / "architecture-contract.json")
    shutil.copytree(ROOT / "docs/architecture/inner", tmp_path / "docs/architecture/inner")
    stub = tmp_path / "uvx"
    stub.write_text(
        f"#!{sys.executable}\n"
        + textwrap.dedent(
            """\
            import json
            import os
            import sys
            from pathlib import Path

            args = sys.argv[1:]
            with Path("calls.jsonl").open("a") as log:
                log.write(json.dumps(args) + "\\n")
            if "archkeel" not in args:
                sys.exit(0)
            source = args[args.index("--from") + 1]
            if "report" in args:
                if os.environ.get("REPORT_REFUSE") != "1":
                    output = Path(args[args.index("--output") + 1])
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output.write_text(json.dumps({"producer_source": source}))
                sys.exit(int(os.environ.get("REPORT_EXIT", "0")))
            elif "validate" in args:
                print(os.environ["NATIVE_RECEIPT"], end="")
                sys.exit(int(os.environ["VALIDATION_EXIT"]))
            else:
                sys.exit(99)
            """
        ),
        encoding="utf-8",
    )
    stub.chmod(0o755)
    (tmp_path / "python").symlink_to(sys.executable)
    env = {
        **os.environ,
        "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
        "MAKEFLAGS": f"ARCHKEEL_REVISION={ALTERNATE_REVISION}",
        "NATIVE_RECEIPT": receipt("UNKNOWN", 2),
        "VALIDATION_EXIT": "2",
        "REPOSITORY": "rapiddweller/datamimic",
        "RUN_ID": "10",
        "RUN_ATTEMPT": "1",
        "GITHUB_EVENT_NAME": "pull_request",
        "HEAD_SHA": "a" * 40,
    }
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@invalid", "commit", "--allow-empty", "-m", "test"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    return tmp_path, env


def test_alternate_pin_reaches_ci_metadata_report_and_native_validation(checker):
    directory, env = checker
    for name in ("Write report metadata", "Generate architecture report", "Capture native validation receipt"):
        result = subprocess.run(["bash", "-e", "-c", step_run(name)], cwd=directory, env=env, capture_output=True)
        assert result.returncode == 0, result.stderr
    output = directory / REPORT_DIR
    source = f"git+https://github.com/rapiddweller/archkeel@{ALTERNATE_REVISION}"
    assert json.loads((output / "metadata.json").read_text())["archkeel_revision"] == ALTERNATE_REVISION
    assert json.loads((output / "architecture.json").read_text())["producer_source"] == source
    assert (output / "validation.json").read_text() == env["NATIVE_RECEIPT"]
    gate = subprocess.run(["make", "architecture-check"], cwd=directory, env=env, capture_output=True)
    assert gate.returncode == 2, gate.stderr
    calls = [json.loads(line) for line in (directory / "calls.jsonl").read_text().splitlines()]
    checker_calls = [args for args in calls if "archkeel" in args]
    assert len(checker_calls) == 4
    assert all(args[args.index("--from") + 1] == source for args in checker_calls)
    assert all("--baseline" not in args for args in checker_calls)
    assert sum("validate" in args for args in checker_calls) == 2


@pytest.mark.parametrize(
    "native_receipt,exit_code",
    [(receipt("PASS", 0), 0), (receipt("FAIL", 1), 1), (receipt("UNKNOWN", 2), 2), ('{"outcome":"refusal"}', 2)],
)
def test_architecture_check_rejects_nonpass(checker, native_receipt, exit_code):
    directory, env = checker
    env.update(NATIVE_RECEIPT=native_receipt, VALIDATION_EXIT=str(exit_code))
    result = subprocess.run(["make", "architecture-check"], cwd=directory, env=env, capture_output=True)
    assert (result.returncode == 0) is (exit_code == 0)
    assert (directory / REPORT_DIR / "validation.json").read_text() == native_receipt


@pytest.mark.parametrize("verdict,exit_code", [("FAIL", 1), ("UNKNOWN", 2)])
def test_nonpassing_verdict_preserves_reports_and_validation(checker, verdict, exit_code):
    directory, env = checker
    env.update(REPORT_EXIT=str(exit_code), VALIDATION_EXIT=str(exit_code), NATIVE_RECEIPT=receipt(verdict, exit_code))
    result = subprocess.run(
        ["make", "architecture-report", "architecture-validation-receipt"],
        cwd=directory,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    output = directory / REPORT_DIR
    assert (output / "architecture.json").exists()
    assert (output / "architecture.report.html").exists()
    assert (output / "validation.json").read_text() == env["NATIVE_RECEIPT"]


def test_refused_report_with_exit_two_cannot_pass_on_fresh_or_stale_files(checker):
    directory, env = checker
    env.update(REPORT_EXIT="2", REPORT_REFUSE="1")
    output = directory / REPORT_DIR
    output.mkdir(parents=True)
    stale = output / "architecture.json"
    stale.write_text('{"stale": true}')
    result = subprocess.run(
        ["make", "architecture-report"],
        cwd=directory,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert not stale.exists()
    assert not (output / "architecture.report.html").exists()


@pytest.mark.parametrize(
    "native_receipt,exit_code,expected",
    [
        (receipt("PASS", 0), 0, 0),
        (receipt("UNKNOWN", 2), 2, 0),
        (receipt("FAIL", 1), 1, 1),
        ('{"outcome":"command_refused","status":null,"exit_code":2}', 2, 1),
        ('{"command":"validate","outcome":"verdict","status":"UNKNOWN","exit_code":2}', 2, 1),
        ('{"command":"validate","outcome":"verdict","status":"UNKNOWN","exit_code":2,"frame":"invalid"}', 2, 1),
        ('{"outcome":"command_refused"}\n' + receipt("UNKNOWN", 2), 2, 1),
        ("not json", 2, 1),
    ],
)
def test_ci_reports_unknown_but_rejects_failures_and_refusals(checker, native_receipt, exit_code, expected):
    directory, env = checker
    summary = directory / "summary.md"
    env.update(NATIVE_RECEIPT=native_receipt, VALIDATION_EXIT=str(exit_code), GITHUB_STEP_SUMMARY=str(summary))
    result = subprocess.run(
        ["bash", "-e", "-c", step_run("Validate architecture contract")],
        cwd=directory,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == expected
    if exit_code == 2 and expected == 0:
        assert "UNKNOWN" in result.stdout and "UNKNOWN" in summary.read_text()


def test_ci_rejects_stale_unknown_receipt_when_make_fails_before_validation(checker):
    directory, env = checker
    output = directory / REPORT_DIR
    output.mkdir(parents=True)
    (output / "validation.json").write_text(receipt("UNKNOWN", 2))
    (directory / "Makefile").unlink()
    env["GITHUB_STEP_SUMMARY"] = str(directory / "summary.md")
    result = subprocess.run(
        ["bash", "-e", "-c", step_run("Validate architecture contract")],
        cwd=directory,
        env=env,
        capture_output=True,
    )
    assert result.returncode != 0


def test_ci_does_not_accept_unknown_for_release_events(checker):
    directory, env = checker
    env.update(GITHUB_EVENT_NAME="push", GITHUB_STEP_SUMMARY=str(directory / "summary.md"))
    result = subprocess.run(
        ["bash", "-e", "-c", step_run("Validate architecture contract")],
        cwd=directory,
        env=env,
        capture_output=True,
    )
    assert result.returncode != 0
