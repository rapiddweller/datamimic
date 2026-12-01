"""Render the modelling rules from plugins/datamimic/skills/generate-test-data/model-rules.json into the skill.

Writes references/model-rules.md and the block between the GENERATED markers in SKILL.md.
Usage: python script/render_model_rules.py          # write
       python script/render_model_rules.py --check  # exit 1 when a generated file is out of date
"""

import json
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / "plugins" / "datamimic" / "skills" / "generate-test-data"
SOURCE = SKILL_DIR / "model-rules.json"
REFERENCE = SKILL_DIR / "references" / "model-rules.md"
SKILL = SKILL_DIR / "SKILL.md"
BEGIN = "<!-- BEGIN GENERATED: model-rules -->"
END = "<!-- END GENERATED: model-rules -->"
FIELDS = ("id", "rule", "reason", "positive", "negative")


@dataclass(frozen=True)
class ModelRule:
    identifier: str
    rule: str
    reason: str
    positive: str
    negative: str


def load_rules(path: Path = SOURCE) -> list[ModelRule]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rules = []
    for entry in data["rules"]:
        missing = [field for field in FIELDS if not str(entry.get(field, "")).strip()]
        if missing:
            raise SystemExit(f"{path.name}: rule {entry.get('id', '?')} lacks {missing}")
        rules.append(ModelRule(entry["id"], entry["rule"], entry["reason"], entry["positive"], entry["negative"]))
    identifiers = [rule.identifier for rule in rules]
    if len(set(identifiers)) != len(identifiers):
        raise SystemExit(f"{path.name}: rule identifiers are not unique")
    return rules


def reference_text(rules: list[ModelRule]) -> str:
    lines = [
        "# Modelling rules",
        "",
        "<!-- Generated from model-rules.json by script/render_model_rules.py. Edit the JSON source. -->",
        "",
        "The rule summary in SKILL.md is generated from the same source.",
        "",
    ]
    for rule in rules:
        lines += [
            f"## {rule.identifier}",
            "",
            rule.rule,
            "",
            f"- Why: {rule.reason}",
            f"- Positive example: {rule.positive}",
            f"- Negative example: {rule.negative}",
            "",
        ]
    return "\n".join(lines).rstrip() + "\n"


def skill_block(rules: list[ModelRule]) -> str:
    lines = [BEGIN, ""]
    for rule in rules:
        lines.append(f"- **{rule.identifier}** {rule.rule}")
    lines += ["", "Details and examples: [model rules](references/model-rules.md).", "", END]
    return "\n".join(lines)


def replace_block(skill_text: str, block: str) -> str:
    start = skill_text.find(BEGIN)
    end = skill_text.find(END)
    if start < 0 or end < 0 or end < start:
        raise SystemExit(f"SKILL.md lacks the GENERATED markers: {BEGIN} ... {END}")
    return skill_text[:start] + block + skill_text[end + len(END) :]


def main(argv: list[str]) -> int:
    check = "--check" in argv
    rules = load_rules()
    skill_text = SKILL.read_text(encoding="utf-8")
    outputs = {
        REFERENCE: reference_text(rules),
        SKILL: replace_block(skill_text, skill_block(rules)),
    }
    stale = [path for path, text in outputs.items() if not path.exists() or path.read_text(encoding="utf-8") != text]
    if check:
        for path in stale:
            print(f"out of date: {path.relative_to(ROOT)}")
        return 1 if stale else 0
    for path, text in outputs.items():
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"written: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
