"""Check where execute statements are allowed."""

from __future__ import annotations

from datamimic_ce.engine.dsl.model.registry import get_valid_children
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import (
    EL_EXECUTE,
    EL_GENERATE,
    EL_NESTED_KEY,
    EL_SETUP,
)


def test_execute_scope_is_setup_and_nested_key_only() -> None:
    assert EL_EXECUTE in get_valid_children(EL_SETUP)
    assert EL_EXECUTE in get_valid_children(EL_NESTED_KEY)
    assert EL_EXECUTE not in get_valid_children(EL_GENERATE)
