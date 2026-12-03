from pathlib import Path

from datamimic_ce.authoring.adapters.linter import lint_descriptor, lint_source


def test_legacy_wrappers_report_attribute_and_location_without_payload(tmp_path: Path) -> None:
    path = tmp_path / "model.xml"
    path.write_text('''<setup rngSeed="1">
  <generate name="grades" count="1">
    <key name="noten" script="{js:createGradeConf(noten_template,1)}"/>
  </generate>
  <variable name="v" source="db" selector="{{ftl:secret_query}}"/>
</setup>''')
    diagnostics = [d for d in lint_descriptor(path).diagnostics if d.rule == "DM321"]
    assert [(d.attribute, d.location.file, d.location.line) for d in diagnostics] == [
        ("script", "model.xml", 3), ("selector", "model.xml", 5)
    ]
    assert all(d.severity == "warning" for d in diagnostics)
    assert all("Python" in d.fix_hint and "selector" in d.fix_hint for d in diagnostics)
    assert "secret_query" not in str(diagnostics)
    assert "createGradeConf" not in str(diagnostics)


def test_legacy_wrapper_warning_avoids_literals_and_placeholders() -> None:
    xml = '''<setup rngSeed="1"><generate name="x" count="1">
      <key name="a" constant="{js:literal}"/>
      <key name="b" script="{property_name}"/>
      <key name="c" script="{js: 1}"/>
      <key name="d" script="'{{ftl:text}}'"/>
    </generate></setup>'''
    diagnostics = [d for d in lint_source(xml).diagnostics if d.rule == "DM321"]
    assert [(d.name, d.attribute) for d in diagnostics] == [("c", "script")]
    assert diagnostics[0].severity == "warning"
