import random
from unittest.mock import MagicMock

import pytest

from datamimic_ce.engine.io.api import describe_targets, open_sources
from datamimic_ce.engine.io.clients.mongodb_client import MongoDBClient
from datamimic_ce.engine.runtime.contexts.context import Context
from datamimic_ce.engine.runtime.tasks.base.counts import get_int_count, resolve_count


def test_get_int_count_handles_missing_digits_and_expression() -> None:
    context = MagicMock(spec=Context)
    context.evaluate_python_expression.return_value = 12

    assert get_int_count(None, context, element_tag="generate") is None
    assert get_int_count("42", context, element_tag="generate") == 42
    assert get_int_count("{value * 3}", context, element_tag="generate") == 12
    context.evaluate_python_expression.assert_called_once_with("value * 3", diagnostic_expression="count")


def test_resolve_count_preserves_explicit_and_bounded_counts() -> None:
    rng = random.Random(7)

    assert resolve_count(4, 8, 9, rng) == 4
    assert resolve_count(None, 8, 9, rng) in range(8, 10)
    assert resolve_count(None, None, 3, rng) in range(0, 4)
    assert resolve_count(None, 3, None, rng) in range(3, 9)
    assert resolve_count(None, None, None, rng) is None


@pytest.mark.parametrize(
    ("minimum", "maximum", "expected"),
    [(0, None, (0, 5)), (3, None, (3, 8)), (None, 0, (0, 0)), (None, 5, (0, 5)), (None, 6, (1, 6)), (3, 3, (3, 3))],
)
def test_resolve_count_draws_once_with_inclusive_bounds(minimum, maximum, expected) -> None:
    rng = MagicMock()
    rng.randint.return_value = expected[1]

    assert resolve_count(None, minimum, maximum, rng) == expected[1]
    rng.randint.assert_called_once_with(*expected)


def test_resolve_count_draws_only_for_a_range() -> None:
    rng = MagicMock()
    rng.randint.return_value = 5

    assert resolve_count(4, 3, 7, rng) == 4
    rng.randint.assert_not_called()

    assert resolve_count(None, 3, 7, rng) == 5
    rng.randint.assert_called_once_with(3, 7)


def test_has_mongodb_upsert_target_requires_upsert_operation_and_mongo_client() -> None:
    clients = {"mongodb": MagicMock(spec=MongoDBClient)}

    assert describe_targets(open_sources("target-test", lambda _: None, clients), {"mongodb.upsert"}).has_mongodb_upsert
    assert not describe_targets(
        open_sources("target-test", lambda _: None, clients), {"mongodb.delete"}
    ).has_mongodb_upsert
    assert not describe_targets(
        open_sources("target-test", lambda _: None, clients), {"mongodb.upsert.extra"}
    ).has_mongodb_upsert
    assert not describe_targets(
        open_sources("target-test", lambda _: None, clients), {"missing.upsert"}
    ).has_mongodb_upsert
    assert not describe_targets(
        open_sources("target-test", lambda _: None, {"mongodb": object()}), {"mongodb.upsert"}
    ).has_mongodb_upsert
