# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Exercise the inventory against real Python source without importing the application."""

import csv
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "script/architecture_study/member_inventory.py"


def test_public_grants_follow_symbols_and_keep_missing_evidence_visible(tmp_path: Path) -> None:
    package = tmp_path / "datamimic_ce"
    package.mkdir()
    (package / "__init__.py").touch()
    (tmp_path / ".archkeel.json").write_text('{"id":"root"}')
    for name in ("provider", "consumer"):
        folder = package / name
        folder.mkdir()
        (folder / "__init__.py").touch()
    provider = package / "provider"
    consumer = package / "consumer"
    (provider / "model.py").write_text(
        "class Needed: pass\n"
        "class OptionalResult: pass\n"
        "class Value: pass\n"
        "class Result:\n"
        "    size: int\n"
        "    @staticmethod\n"
        "    def parse(text: str) -> int: return len(text)\n"
        "def read(limit: int, *, ordered: bool = True) -> Result: return Result()\n"
        "def unused() -> None: pass\n"
        "def indirect() -> None: pass\n"
        "def select(value: Needed) -> OptionalResult | None: return None\n"
        "def get_value() -> Value: return Value()\n"
        "KEY = 'count'\n"
    )
    (provider / "__init__.py").write_text(
        "from .model import KEY, Result, read as load, unused, indirect\nparse = Result.parse\n"
    )
    binding = "datamimic_ce.provider:"
    names = ("load", "parse", "unused", "indirect")
    operations: list[dict[str, object]] = [{"name": name, "binding": binding + name} for name in names]
    operations[0]["signature"] = {"parameters": [{"name": "limit", "type": "integer"}], "returns": "Result"}
    (provider / ".archkeel.json").write_text(
        json.dumps(
            {
                "id": "provider",
                "provides": [{"id": "data", "operations": operations}],
                "types": [{"name": "Result", "binding": binding + "Result"}]
                + [
                    {"name": name, "binding": "datamimic_ce.provider.model:" + name}
                    for name in ("Needed", "OptionalResult", "Value")
                ],
                "constants": [{"name": "KEY", "binding": binding + "KEY"}],
            }
        )
    )
    (consumer / ".archkeel.json").write_text(
        json.dumps(
            {
                "id": "consumer",
                "requires": [
                    {
                        "component": "provider",
                        "rationale": "Read the size.",
                        "through": ["data." + name for name in names],
                        "uses": [{"type": "Result", "members": ["size"]}]
                        + [{"type": name, "members": []} for name in ("Needed", "OptionalResult", "Value")],
                        "constants": ["KEY"],
                    }
                ],
            }
        )
    )
    (consumer / "reader.py").write_text(
        "from ..provider import KEY, load as fetch, parse, indirect\n"
        "def unused() -> None: pass\n"
        "unused()\n"
        "size = fetch(parse(KEY)).size\n"
        "from ..provider.model import select, get_value\n"
        "def forward(value): return select(value)\n"
        "v = get_value()\n"
    )
    (package / "other.py").write_text("from .provider import unused\nunused()\n")

    def report(*flags: str) -> list[dict[str, str]]:
        output = subprocess.run(
            [sys.executable, str(SCRIPT), *flags], cwd=tmp_path, check=True, text=True, capture_output=True
        )
        assert not output.stderr
        return list(csv.DictReader(output.stdout.splitlines()))

    public = report("--public")
    assert len(public) == 9
    rows = {row["grant"]: row for row in public}
    load = rows["data.load"]
    assert load["consumer"] == "consumer" and load["owner"] == "provider"
    assert load["definition"] == "datamimic_ce.provider.model.read"
    assert load["evidence"] == "call" and load["site"] == "datamimic_ce/consumer/reader.py:4"
    assert load["inputs"] == "limit: int, *, ordered: bool=True"
    assert load["output"] == "Result"
    assert json.loads(load["contract_signature"]) == operations[0]["signature"]
    assert rows["data.parse"]["definition"] == "datamimic_ce.provider.model.Result.parse"
    assert rows["data.parse"]["inputs"] == "text: str"
    assert rows["data.parse"]["contract_signature"] == ""
    assert rows["data.indirect"]["evidence"] == "import"
    assert rows["data.unused"]["evidence"] == "unresolved" and not rows["data.unused"]["site"]
    assert rows["KEY"]["evidence"] == "reference"
    assert rows["Result"]["evidence"] == "typed" and rows["Result"]["member"] == "size"
    assert rows["Result"]["purpose"] == "Read the size."
    assert rows["Needed"]["evidence"] == "parameter"
    assert rows["OptionalResult"]["evidence"] == "possible-result"
    assert rows["Value"]["evidence"] == "result"
    assert report() == [
        {
            "consumer": "consumer",
            "owner": "provider",
            "type": "Result",
            "member": "size",
            "purpose": "Read the size.",
            "audience": "production",
            "evidence": "typed",
            "site": load["site"],
        }
    ]
