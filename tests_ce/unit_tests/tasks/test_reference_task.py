# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

import json
import random
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from random import Random
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from datamimic_ce.engine.dsl import api as dsl_api
from datamimic_ce.engine.dsl.statements.values.references.reference_statement import (
    ReferenceDeclaration,
    ReferenceField,
    ReferenceStatement,
)
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution
from datamimic_ce.engine.io.api import DataSourcePagination, open_sources
from datamimic_ce.engine.io.clients.database_client import DatabaseClient
from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.tasks.sources.reference import load_reference_source
from datamimic_ce.engine.runtime.tasks.values.reference.task import ReferenceTask
from datamimic_ce.errors import IssueCode, TaskConfigError


def test_api_reference_field_is_canonical_type():
    assert dsl_api.ReferenceField is ReferenceField
    assert "ReferenceField" in dsl_api.__all__


class TestReferenceTask(unittest.TestCase):
    def setUp(self):
        self.statement = MagicMock(spec=ReferenceStatement)
        self.statement.declaration = ReferenceDeclaration(
            "test_name", "test_source", "test_type", [ReferenceField("test_name", "test_key")], None, None, None
        )
        self.pagination = MagicMock(spec=DataSourcePagination)
        self.pagination.limit = 2
        self.pagination.skip = 0
        self.context = MagicMock(spec=GenIterContext)
        # ReferenceTask reads ctx.rng directly; the random module exposes the
        # same callable API as a Random instance, so it works as a drop-in.
        self.context.rng = random
        # Unique selection uses the statement's stable distribution seed.
        self.context.root.stable_distribution_seed.return_value = 42
        self.rdbms_client = MagicMock(spec=RdbmsClient)
        self.context.root.sources = open_sources("reference-test", lambda _: None, {"test_source": self.rdbms_client})

    def test_init(self):
        """Test initialization of ReferenceTask."""
        task = ReferenceTask(self.statement)
        self.assertEqual(task.statement, self.statement)
        self.assertIsNone(task._pagination)
        self.assertIsNone(task._iterator)

        task_with_pagination = ReferenceTask(self.statement, self.pagination)
        self.assertEqual(task_with_pagination._pagination, self.pagination)

    def test_execute_unsupported_client(self):
        """A source that is neither an RDBMS nor a MongoDB client is rejected with a
        message naming the reference and both supported client kinds."""
        self.context.root.sources = open_sources("reference-test", lambda _: None, {"test_source": MagicMock()})
        task = ReferenceTask(self.statement)

        with self.assertRaises(ValueError) as context:
            task.execute(self.context)

        message = str(context.exception)
        self.assertIsInstance(context.exception, TaskConfigError)
        self.assertIs(context.exception.issue_code, IssueCode.TASK_REFERENCE_UNSUPPORTED_SOURCE)
        self.assertIn("test_name", message)
        self.assertIn("relational or MongoDB", message)

    def test_execute_unsupported_database_client(self):
        """A generic database client is not a supported reference source."""
        self.context.root.sources = open_sources(
            "reference-test", lambda _: None, {"test_source": MagicMock(spec=DatabaseClient)}
        )
        task = ReferenceTask(self.statement)

        with self.assertRaises(TaskConfigError) as caught:
            task.execute(self.context)
        self.assertIs(caught.exception.issue_code, IssueCode.TASK_REFERENCE_UNSUPPORTED_SOURCE)

    def test_execute_empty_dataset(self):
        """Test execution with empty dataset."""
        self.rdbms_client.get_random_rows_by_columns.return_value = []
        task = ReferenceTask(self.statement)

        with self.assertRaises(ValueError) as context:
            task.execute(self.context)

        self.assertIsInstance(context.exception, TaskConfigError)
        self.assertIs(context.exception.issue_code, IssueCode.TASK_REFERENCE_NO_DATA)
        self.assertIn("test_name", str(context.exception))

    def test_execute_unique_values(self):
        """Test execution with unique values requirement."""
        self.statement.declaration = replace(self.statement.declaration, unique=True)
        dataset = [1, 2, 3, 4, 5]
        self.rdbms_client.get_random_rows_by_columns.return_value = [(v,) for v in dataset]
        task = ReferenceTask(self.statement, self.pagination)

        # First execution
        result1 = task.execute(self.context)
        self.assertIn(result1, dataset)

        # Second execution
        result2 = task.execute(self.context)
        self.assertIn(result2, dataset)
        self.assertNotEqual(result1, result2)  # Values should be unique

    def test_unique_exhaustion_preserves_text_with_portable_category(self):
        from datamimic_ce.errors import ErrorCode

        self.statement.declaration = replace(self.statement.declaration, unique=True)
        task = ReferenceTask(self.statement, self.pagination)
        task._iterator = iter([{"test_name": 17}])
        self.assertEqual(task.execute(self.context), 17)
        with self.assertRaises(TaskConfigError) as caught:
            task.execute(self.context)
        error = caught.exception
        self.assertIsInstance(error, ValueError)
        self.assertIs(error.error_code, ErrorCode.TASK_CONFIG)
        self.assertIsNone(error.issue_code)
        self.assertEqual(
            str(error),
            "Cannot generate more unique values for <reference> 'test_name': source exhausted",
        )
        self.assertIsNone(error.__cause__)
        self.assertTrue(error.__suppress_context__)

    def test_execute_non_unique_values(self):
        """Test execution without unique values requirement."""
        self.statement.declaration = replace(self.statement.declaration, unique=False)
        dataset = [1, 2, 3]
        self.rdbms_client.get_random_rows_by_columns.return_value = [(v,) for v in dataset]
        task = ReferenceTask(self.statement)

        result = task.execute(self.context)
        self.assertIn(result, dataset)

    def test_execute_unique_values_insufficient_data(self):
        """Test execution with unique values requirement but insufficient data."""
        self.statement.declaration = replace(self.statement.declaration, unique=True)
        self.pagination.limit = 5
        dataset = [1, 2, 3]  # Only 3 values available
        self.rdbms_client.get_random_rows_by_columns.return_value = [(v,) for v in dataset]
        task = ReferenceTask(self.statement, self.pagination)

        with self.assertRaises(ValueError) as context:
            task.execute(self.context)

        self.assertIn("Cannot generate 5 unique values", str(context.exception))

    def test_seeded_rng_makes_reference_replay_identically(self):
        """<reference> picks must replay byte-identically when ctx.rng is seeded.

        Stands in for a full DSL-level reference scenario (which requires RDBMS
        scaffolding). Locks in that ReferenceTask honours ctx.rng for both the
        unique (rng.sample) and non-unique (rng.choice) paths.
        """
        dataset = list(range(20))
        self.rdbms_client.get_random_rows_by_columns.return_value = [(v,) for v in dataset]

        def _collect(unique: bool) -> list:
            self.statement.declaration = replace(self.statement.declaration, unique=unique)
            picks: list = []
            for _ in range(2):
                self.context.rng = Random(42)
                task = ReferenceTask(self.statement, self.pagination)
                picks.append(task.execute(self.context))
            return picks

        unique_picks = _collect(True)
        self.assertEqual(unique_picks[0], unique_picks[1])
        non_unique_picks = _collect(False)
        self.assertEqual(non_unique_picks[0], non_unique_picks[1])

    def test_execute_with_context_field_addition(self):
        """Test execution with context that supports field addition."""
        self.statement.declaration = replace(self.statement.declaration, unique=False)
        dataset = [42]
        self.rdbms_client.get_random_rows_by_columns.return_value = [(v,) for v in dataset]
        self.context.add_current_product_field = MagicMock()

        task = ReferenceTask(self.statement)
        result = task.execute(self.context)

        self.assertEqual(result, 42)
        self.context.add_current_product_field.assert_called_once_with("test_name", 42)

    def test_task_delegates_loading_mapping_and_selection_to_source_loader(self):
        """ReferenceTask owns iteration/context mutation, not datasource policy."""
        selected = [{"test_name": 17}, {"test_name": 23}]
        task = ReferenceTask(self.statement, self.pagination)

        with patch(
            "datamimic_ce.engine.runtime.tasks.values.reference.task.load_reference_source",
            return_value=selected,
        ) as load_reference_source:
            assert task.execute(self.context) == 17
            assert task.execute(self.context) == 23

        load_reference_source.assert_called_once_with(self.context, self.statement, self.pagination)
        self.rdbms_client.get_random_rows_by_columns.assert_not_called()

    def test_source_loader_maps_columns_and_consumes_one_stable_seed(self):
        self.statement.declaration = replace(
            self.statement.declaration,
            fields=[
                ReferenceField("id", "source_id"),
                ReferenceField("name", "source_name"),
                ReferenceField("amount", "source_amount"),
                ReferenceField("nested", "source_nested"),
            ],
        )
        self.statement.full_name = "customer_reference"
        self.statement.declaration = replace(self.statement.declaration, unique=False)
        self.statement.declaration = replace(self.statement.declaration, distribution=SourceDistribution.ORDERED)
        self.statement.declaration = replace(self.statement.declaration, cyclic=False)
        amount = Decimal("1.25")
        nested = {"tags": ["native", None]}
        source_rows = [(1, "Ada", amount, nested), (2, "Bert", None, None), (3, "Cam", amount, nested)]
        self.rdbms_client.get_random_rows_by_columns.return_value = source_rows

        rows = load_reference_source(self.context, self.statement, self.pagination)

        assert rows == [
            {"id": 1, "name": "Ada", "amount": amount, "nested": nested},
            {"id": 2, "name": "Bert", "amount": None, "nested": None},
        ]
        assert rows is not source_rows
        assert isinstance(rows[0], dict)
        assert rows[0]["amount"] is amount
        assert rows[0]["nested"] is nested
        self.rdbms_client.get_random_rows_by_columns.assert_called_once_with(
            "test_type", ["source_id", "source_name", "source_amount", "source_nested"]
        )
        self.context.root.stable_distribution_seed.assert_called_once_with("customer_reference")

    def test_source_loader_rejects_fewer_cells_than_targets(self):
        self.statement.declaration = replace(
            self.statement.declaration,
            fields=[ReferenceField("id", "source_id"), ReferenceField("amount", "source_amount")],
        )
        self.rdbms_client.get_random_rows_by_columns.return_value = [(1,)]

        with self.assertRaisesRegex(ValueError, r"zip\(\) argument 2 is shorter than argument 1"):
            load_reference_source(self.context, self.statement, self.pagination)

        self.context.root.stable_distribution_seed.assert_not_called()

    def test_source_loader_rejects_more_cells_than_targets(self):
        self.statement.declaration = replace(
            self.statement.declaration,
            fields=[ReferenceField("id", "source_id"), ReferenceField("amount", "source_amount")],
        )
        self.rdbms_client.get_random_rows_by_columns.return_value = [(1, Decimal("1.25"), None)]

        with self.assertRaisesRegex(ValueError, r"zip\(\) argument 2 is longer than argument 1"):
            load_reference_source(self.context, self.statement, self.pagination)

        self.context.root.stable_distribution_seed.assert_not_called()

    def test_random_reference_uses_one_seed_and_one_choice_per_page_row(self):
        self.statement.full_name = "customer_reference"
        self.statement.declaration = replace(self.statement.declaration, unique=False)
        self.statement.declaration = replace(self.statement.declaration, distribution=None)
        self.statement.declaration = replace(self.statement.declaration, cyclic=False)
        self.pagination.limit = 3
        self.context.rng = MagicMock()
        self.context.rng.choice.side_effect = lambda records: records[0]
        self.rdbms_client.get_random_rows_by_columns.return_value = [(1,), (2,)]

        rows = load_reference_source(self.context, self.statement, self.pagination)

        assert rows == [{"test_name": 1}] * 3
        self.context.root.stable_distribution_seed.assert_called_once_with("customer_reference")
        assert self.context.rng.choice.call_count == 3

    def test_random_reference_nonpositive_window_does_not_access_rng(self):
        self.statement.full_name = "customer_reference"
        self.statement.declaration = replace(self.statement.declaration, unique=False)
        self.statement.declaration = replace(self.statement.declaration, distribution=None)
        self.statement.declaration = replace(self.statement.declaration, cyclic=False)
        self.rdbms_client.get_random_rows_by_columns.return_value = [(1,), (2,)]
        context_without_rng = SimpleNamespace(root=self.context.root)

        for limit in (0, -1):
            self.pagination.limit = limit
            self.context.root.stable_distribution_seed.reset_mock()

            rows = load_reference_source(context_without_rng, self.statement, self.pagination)

            assert rows == []
            self.context.root.stable_distribution_seed.assert_called_once_with("customer_reference")

    def test_rebuilt_reference_tasks_match_5c193035(self):
        cases = json.loads(Path(__file__).with_name("reference_selection.json").read_text(encoding="utf-8"))
        self.statement.full_name = "items"
        self.rdbms_client.get_random_rows_by_columns.return_value = [(1,), (2,), (3,), (4,)]
        for distribution, cyclic, unique, expected, seeds in cases:
            with self.subTest(distribution=distribution, cyclic=cyclic, unique=unique):
                self.statement.declaration = replace(
                    self.statement.declaration,
                    distribution=SourceDistribution(distribution) if distribution is not None else None,
                )
                self.statement.declaration = replace(self.statement.declaration, cyclic=cyclic)
                self.statement.declaration = replace(self.statement.declaration, unique=unique)
                self.context.root.generators = {}
                self.context.unique_cursors = {}
                self.context.root.stable_distribution_seed.reset_mock()
                self.context.rng = Random(7)
                rows = []
                try:
                    for _ in range(5):
                        rows.append(ReferenceTask(self.statement).execute(self.context))
                except TaskConfigError as error:
                    rows.append(str(error))
                assert rows == expected
                assert self.context.root.stable_distribution_seed.call_count == seeds

    def test_explicit_random_without_cycle_redraws_when_rebuilt(self):
        self.statement.declaration = replace(
            self.statement.declaration, distribution=SourceDistribution.RANDOM, cyclic=False
        )
        self.context.root.generators = {}
        self.rdbms_client.get_random_rows_by_columns.side_effect = [[(1,)], [(2,)]]
        assert [ReferenceTask(self.statement).execute(self.context) for _ in range(2)] == [1, 2]

    def test_unpaged_cyclic_reference_shares_root_rotation_across_rebuilt_tasks(self):
        self.statement.declaration = replace(self.statement.declaration, cyclic=True)
        self.statement.full_name = "customer_reference"
        self.context.root.generators = {}
        first = ReferenceTask(self.statement)
        second = ReferenceTask(self.statement)

        with patch(
            "datamimic_ce.engine.runtime.tasks.values.reference.task.load_reference_source",
            return_value=[{"test_name": "Ada"}, {"test_name": "Bert"}],
        ) as load_reference_source:
            assert first.execute(self.context) == "Ada"
            assert second.execute(self.context) == "Bert"

        load_reference_source.assert_called_once_with(self.context, self.statement, None)
        assert "<reference>-cycle|customer_reference" in self.context.root.generators


if __name__ == "__main__":
    unittest.main()
