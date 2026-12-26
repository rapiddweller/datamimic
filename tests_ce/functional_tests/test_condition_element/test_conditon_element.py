# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com


from pathlib import Path

import pytest

from datamimic_ce.authoring.adapters.linter import lint_descriptor
from datamimic_ce.engine.dsl.api import DescriptorParser
from datamimic_ce.engine.io.api import load_connection_profile
from datamimic_ce.errors import ConditionEvaluationError, IssueCode
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest


class TestConditionElement:
    _test_dir = Path(__file__).resolve().parent

    def test_condition_element(self):
        test_engine = DataMimicTest(
            test_dir=self._test_dir, filename="test_condition_element.xml", capture_test_result=True
        )
        test_engine.test_with_timer()
        result = test_engine.capture_result()
        assert len(result) == 1
        data = result["CONDITIONTEST"]
        for e in data:
            if e["condition"] == "user_logged_in":
                assert e.get("IfCondition") == "Show logged content"
            elif e["condition"] == "user_is_premium":
                assert e.get("ElseIfCondition") == "Show gold message"
            else:
                assert e.get("ElseCondition") == "Redirect to login page"

    def test_conditional_sequences_only_advance_in_the_selected_branch(self):
        descriptor = self._test_dir / "conditional_sequence.xml"
        lint = lint_descriptor(descriptor)
        assert lint.ok, lint.diagnostics
        assert [d.rule for d in lint.diagnostics if d.rule in {"DM317", "DM318"}] == ["DM318"] * 3

        engine = DataMimicTest(test_dir=self._test_dir, filename=descriptor.name, capture_test_result=True)
        engine.test_with_timer()
        assert engine.capture_result()["lines"] == [
            {"position": 1, "first": 10},
            {"position": 2, "middle": 20},
            {"position": 3, "middle": 21},
            {"position": 4, "last": 30},
        ]

    def test_unconditional_sequence_exhaustion_is_rejected(self):
        lint = lint_descriptor(self._test_dir / "exhausted_sequence.xml")
        assert not lint.ok
        (error,) = [d for d in lint.diagnostics if d.rule in {"DM317", "DM318"}]
        assert error.rule == "DM317"
        assert "capacity=2, demand=3" in error.message

    def test_duplicate_else_is_rejected_before_execution(self):
        with pytest.raises(ConditionEvaluationError) as error:
            DescriptorParser.parse(
                self._test_dir / "duplicate_else.xml", None, "production", profile_loader=load_connection_profile
            )
        assert error.value.issue_code is IssueCode.CONDITION_ELSE_DUPLICATE
