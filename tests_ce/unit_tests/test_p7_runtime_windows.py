# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""P7 windows: compiled-expression names, frame ownership and generator signature metadata.

The tests pin the rebuilds against the behaviour they replace: nested code constants are still read,
an exception raised by called code still counts as a call failure, and string annotations still decide
which generator attributes are quoted as text.
"""

import inspect
from types import SimpleNamespace
from typing import get_args

import pytest

from datamimic_ce.domains.api import BaseLiteralGenerator, iter_generator_types
from datamimic_ce.engine.runtime.contexts.context import SetupContext
from datamimic_ce.engine.runtime.scripting.evaluation import _read_names, evaluate_python, is_unresolved_lookup
from datamimic_ce.engine.runtime.tasks.values.construction.factory import (
    RUNTIME_GENERATOR_TYPES,
    GeneratorUtil,
    _accepts_text,
    _is_rng_generator,
)
from datamimic_ce.errors import GeneratorConfigError, IssueCode, TaskConfigError


class CustomTextGenerator:
    """A user generator with a string annotation and a numeric attribute."""

    def __init__(self, label: "str | None" = None, amount: int = 0) -> None:
        self.label = label
        self.amount = amount


Text = str


class AliasedTextGenerator:
    """A user generator whose string annotation resolves through an alias in the setup namespace."""

    def __init__(self, label: "Text | None" = None, amount: int = 0) -> None:
        self.label = label
        self.amount = amount


def _util() -> GeneratorUtil:
    return GeneratorUtil(SimpleNamespace())


def _setup_context(**namespace: object) -> SetupContext:
    """A setup context with only the executed script namespace, enough for generator lookup."""
    context = object.__new__(SetupContext)
    context._namespace = dict(namespace)
    return context


def _raise_attribute_error(kind: str) -> object:
    raise AttributeError(kind)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("(lambda x=seed: x.field)()", {"seed", "field"}),
        ("[row.value for row in rows]", {"value", "rows"}),
        ("(row.value for row in rows)", {"value", "rows"}),
    ],
)
def test_nested_code_constants_keep_their_names(expression: str, expected: set[str]) -> None:
    assert _read_names(expression) == expected


def test_frame_from_called_code_is_not_an_unresolved_lookup() -> None:
    """Negative control: a failure below the expression frame in another module is a call failure."""
    with pytest.raises(TaskConfigError) as raised:
        evaluate_python("build('attribute')", {}, {"build": _raise_attribute_error})

    assert isinstance(raised.value.__cause__, AttributeError)
    assert is_unresolved_lookup(raised.value) is False


def test_custom_signature_without_rng_needs_only_parameter_membership() -> None:
    class Parameters(dict):
        def get(self, key):
            return self[key]

    class Signature(inspect.Signature):
        @property
        def parameters(self):
            return Parameters()

    class Generator(BaseLiteralGenerator):
        __signature__ = Signature()

    assert not _is_rng_generator(Generator)


def test_every_registered_generator_keeps_its_text_parameter_classification() -> None:
    classes = (*iter_generator_types(), *RUNTIME_GENERATOR_TYPES)
    assert classes
    for cls in classes:
        raw = inspect.signature(cls).parameters
        evaluated = inspect.signature(cls, eval_str=True).parameters
        for name, parameter in raw.items():
            annotation = evaluated[name].annotation
            before = str in (get_args(annotation) or (annotation,))
            assert _accepts_text(parameter.annotation) is before, (cls.__name__, name)


def test_attribute_form_quotes_text_and_literals_for_a_custom_generator() -> None:
    util = _util()
    util._class_dict[CustomTextGenerator.__name__] = CustomTextGenerator

    rendered = util.attribute_call(
        "CustomTextGenerator", [("label", "label", "customer.test"), ("amount", "amount", "2")], "key", "sample"
    )

    assert rendered == "CustomTextGenerator(label='customer.test', amount=2)"


def test_attribute_form_resolves_an_aliased_annotation_for_a_custom_generator() -> None:
    """The alias is read from the executed library namespace; the annotation text is never evaluated."""
    assert _accepts_text("Text | None") is False
    assert _accepts_text("Text | None", lambda name: None) is False
    assert _accepts_text("Text | None", {"Text": str}.get) is True

    context = _setup_context(**{AliasedTextGenerator.__name__: AliasedTextGenerator, "Text": str})
    util = GeneratorUtil(context)

    rendered = util.attribute_call(
        "AliasedTextGenerator", [("label", "label", "customer.test"), ("amount", "amount", "2")], "key", "sample"
    )

    assert rendered == "AliasedTextGenerator(label='customer.test', amount=2)"


def test_attribute_form_keeps_builtin_generator_arguments() -> None:
    util = _util()

    assert util.attribute_call("DateTimeGenerator", [("min", "min", "2026-01-01")], "key", "sample") == (
        "DateTimeGenerator(min='2026-01-01')"
    )
    assert util.attribute_call("IntegerGenerator", [("min", "min", "1")], "key", "sample") == (
        "IntegerGenerator(min=1)"
    )


def test_text_detection_negative_control_ignores_nested_generic_arguments() -> None:
    """A nested generic argument must not turn a parameter into a text parameter (#855 behaviour)."""
    assert _accepts_text("list[str] | None") is False


def test_numeric_attribute_still_rejects_non_literal_text() -> None:
    with pytest.raises(GeneratorConfigError) as raised:
        _util().attribute_call("IntegerGenerator", [("min", "min", "not-a-number")], "key", "sample")

    assert raised.value.issue_code is IssueCode.GENERATOR_CREATE_FAILED


def test_unknown_parameter_still_has_its_named_error() -> None:
    with pytest.raises(GeneratorConfigError) as raised:
        _util().attribute_call("IntegerGenerator", [("typo", "typo", "1")], "key", "sample")

    assert raised.value.issue_code is IssueCode.GENERATOR_ARGUMENT_UNKNOWN
