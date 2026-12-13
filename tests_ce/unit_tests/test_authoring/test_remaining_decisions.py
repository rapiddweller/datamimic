# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Observable decisions recorded on 9ed33433 (#915)."""

import json
import random
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from unittest.mock import Mock, patch

from lxml import etree
from pydantic import ValidationError

from datamimic_ce.authoring.adapters.linter import lint_descriptor, lint_source
from datamimic_ce.authoring.application.project_run import read_run_output
from datamimic_ce.authoring.application.use_cases import runtime_version
from datamimic_ce.authoring.domain.include_sites import IncludeSite
from datamimic_ce.authoring.domain.requests import BuildRequestV5, RejectedBuild
from datamimic_ce.authoring.domain.script_semantics import admits_python_library
from datamimic_ce.authoring.domain.static_descriptors import _opaque
from datamimic_ce.authoring.ports import ProjectFiles
from datamimic_ce.domains.domain_core.runtime import determinism
from datamimic_ce.domains.finance.generators.transaction_generator import TransactionGenerator
from datamimic_ce.domains.healthcare.generators.patient_generator import PatientGenerator
from datamimic_ce.domains.healthcare.models.patient import Patient
from datamimic_ce.domains.shared.use_cases.address_api import AddressRequest, generate
from datamimic_ce.engine.dsl.api import ExecuteStatement
from datamimic_ce.engine.runtime import logging as runtime_logging
from datamimic_ce.errors import DomainError
from tests_ce.unit_tests.test_authoring.test_authoring_boundary_equivalence import _script_message
from tests_ce.unit_tests.test_authoring.test_csv_separator_diagnostic import _payload, _project, _separator_findings


def _reads_record(record, artifact):
    files = Mock(spec=ProjectFiles)
    files.read_contained_project_file.side_effect = FileNotFoundError
    read_run_output(files, record, artifact, offset=0, limit=1)
    return files.read_contained_project_file.called


def _version_outcomes():
    results = {}
    for version in (PackageNotFoundError, None, "", "unknown", "Unknown", "1.2.3"):
        with (
            patch.object(determinism, "version", return_value=version) as lookup,
            patch.object(runtime_logging.logger, "info") as info,
        ):
            if version is PackageNotFoundError:
                lookup.side_effect = version
            runtime_logging.log_system_info()
            proof = determinism.determinism_proof(1, "digest")
            label = "missing" if version is PackageNotFoundError else repr(version)
            results[f"version:{label}"] = [
                [call.args[0] for call in info.call_args_list if "lib version:" in call.args[0]],
                proof["engine_version"],
                proof["faker_version"],
                runtime_version().ce_version,
            ]
    return results


def _outcomes(root):
    results = {}
    for fields in ({"environment_bindings": [{}]}, {"version": "0"}, {"environment_bindings": [{}], "version": "0"}):
        try:
            BuildRequestV5.model_validate(fields)
        except ValidationError as error:
            rejected = RejectedBuild.from_model_validation(error)
            results[str(fields)] = [rejected.phase.value, [d.remediation for d in rejected.diagnostics]]
    for uri in ("", "a.xml", "a{.xml", "a}.xml", "a:b.xml", "a\\b.xml"):
        path = root / "entry.xml"
        path.write_text(f'<setup><include uri="{uri}"/></setup>', encoding="utf-8")
        site = IncludeSite(etree.Element("include"), uri)
        results[f"include:{uri}"] = [
            str(site.literal_path),
            [d.rule for d in lint_descriptor(path).diagnostics if d.rule == "DM405"],
        ]
    for header in ("state.id", "state.ID", "state.id\n", "AL"):
        generator = TransactionGenerator(dataset="US", rng=random.Random(1))
        with patch(
            "datamimic_ce.domains.finance.generators.transaction_generator.read_csv_rows",
            return_value=[(header, "first"), ("NY", "second")],
        ):
            results[f"city:{header}"] = [generator.get_location() for _ in range(5)]
    for name in ("inline", "inline\n", "/x", "\\x", "C:x", "a..b", "a\\b", "lib/x.py"):
        results[f"script:{name}"] = _script_message(name)
    for folder in ("docs/runs/id", "docs/runs/..", "docs/runs/a:b", "docs/runs/a\\b", "docs/run/id", "docs/runs/a/b"):
        results[f"record:{folder}"] = _reads_record(folder, "output/id/a.csv")
    for name in ("a.CSV", ".csv", "a.csv\n", "a.json", "a", "a:b.csv", "a\\b.csv", "../a.csv"):
        results[f"artifact:{name}"] = _reads_record("docs/runs/id", f"output/id/{name}")
    for kind, uri in (
        (None, None),
        (None, "a.PY"),
        (None, "a.sh"),
        (None, "a.sql"),
        (None, "a.txt"),
        ("python", "a.sql"),
        ("PYTHON", None),
        ("python\n", None),
    ):
        language = ExecuteStatement.language(kind, uri)
        results[f"language:{kind}:{uri}"] = [
            language,
            *[admits_python_library(language, target=t, script=s) for t, s in ((None, None), ("", None), (None, ""))],
        ]
    for attr in (
        'generator="X"',
        'generator="X("',
        'converter=")"',
        'converter="("',
        'name="("',
        'name="{"',
        'name="}"',
        'name="ok"',
    ):
        results[attr] = _opaque(etree.fromstring(f"<key {attr}/>"))
    for value in (
        "IntegerGenerator()",
        "IntegerGenerator(min=1)",
        "IntegerGenerator(max=2)",
        "IntegerGenerator(admin",
        "Other(min=1)",
    ):
        xml = f'<setup><generate name="g" count="1"><key name="x" generator="{value}"/></generate></setup>'
        results[value] = [d.message for d in lint_source(xml).diagnostics if d.rule == "DM310"]
    for descriptor in ("pipe_default_comma.xml", "pipe_default_pipe.xml"):
        folder = root / descriptor
        folder.mkdir()
        _project(folder, "pipe_rows.ent.csv", descriptor)
        results[descriptor] = [
            [d["rule"], d["severity"], d["message"]] for d in _separator_findings(_payload(folder, "dry-run"))
        ]
    patient = Patient(PatientGenerator(dataset="US", rng=random.Random(1)))
    results["unset"] = "primary_doctor" in patient.to_dict()
    for doctor in (None, "Dr"):
        patient.primary_doctor = doctor
        results[f"doctor:{doctor}"] = patient.to_dict()["primary_doctor"]
    for constraints in ({}, {"country": "US"}, {"country": None}, {"country": "DE"}):
        try:
            generate(AddressRequest(constraints=constraints))
        except DomainError as exc:
            results[str(constraints)] = str(exc)
        else:
            results[str(constraints)] = "accepted"
    return results


def test_remaining_decisions(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "remaining_decisions_9ed33433.json"
    assert _outcomes(tmp_path) | _version_outcomes() == json.loads(fixture.read_text(encoding="utf-8"))
