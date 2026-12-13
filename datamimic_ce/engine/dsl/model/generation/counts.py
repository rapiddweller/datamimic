# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Interpret a validated count without evaluating scripts, drawing a value or reading a source."""

from typing import TypeAlias

GenerationCount: TypeAlias = int | str | tuple[int, int] | None


def declared_count(count: str | None, minimum: int | None, maximum: int | None) -> GenerationCount:
    """A literal, expression body, inclusive range, or no declared amount."""
    if count is not None:
        return int(count) if count.isdigit() else count[1:-1]
    span = 5
    if minimum is None:
        return None if maximum is None else (max(0, maximum - span), maximum)
    return minimum, minimum + span if maximum is None else maximum
