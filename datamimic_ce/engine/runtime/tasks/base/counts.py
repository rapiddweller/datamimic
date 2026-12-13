"""Count evaluation and range resolution for runtime tasks."""

from typing import SupportsIndex, SupportsInt

from datamimic_ce.engine.dsl.api import ATTR_COUNT, TimeSeriesConfig
from datamimic_ce.engine.dsl.model.generation.counts import GenerationCount
from datamimic_ce.engine.runtime.contexts.context import Context
from datamimic_ce.errors import (
    GUIDANCE_COUNT_SCOPE,
    DescriptorLocation,
    DomainError,
    IssueCode,
    TaskConfigError,
    UserErrorBase,
    task_config_error,
)


def resolve_count(
    count: GenerationCount, context: Context, *, element_tag: str, series: TimeSeriesConfig | None = None
) -> int | None:
    """Resolve the declaration in the original stream order, before invoking generators."""
    if isinstance(count, str):
        count = _evaluate_count(count, context, element_tag)
    if isinstance(count, tuple):
        return context.rng.randint(*count)
    if series is not None:
        return series.row_count(count)
    # Accessing the lazy stream reserves a child seed even for literal and source counts.
    # Series never reserved this stream. Expressions must run before it is acquired.
    _ = context.rng
    return count


def _evaluate_count(count: str, context: Context, element_tag: str) -> int:
    location = DescriptorLocation(element_tag, attribute=ATTR_COUNT)
    try:
        value = context.evaluate_python_expression(count, diagnostic_expression=ATTR_COUNT)
    except TaskConfigError as error:
        if error.issue_code is not IssueCode.TASK_EXPRESSION_EVAL_FAILED:
            raise
        cause = error.__cause__
        if isinstance(cause, NameError | AttributeError):
            raise task_config_error(
                code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
                expr=ATTR_COUNT,
                error=f"{type(cause).__name__}: {GUIDANCE_COUNT_SCOPE}",
                location=location,
            ) from cause
        error.locate_if_missing(location)
        raise
    if isinstance(value, str | bytes | bytearray | SupportsInt | SupportsIndex):
        try:
            return int(value)
        except (UserErrorBase, DomainError):
            raise
        except (ArithmeticError, TypeError, ValueError) as error:
            raise task_config_error(
                code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
                expr=ATTR_COUNT,
                error=f"{type(error).__name__}; count must evaluate to an integer-compatible value",
                location=location,
            ) from error
    raise task_config_error(
        code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
        expr=ATTR_COUNT,
        error=f"count must evaluate to an integer-compatible value, got {type(value).__name__}",
        location=location,
    )
