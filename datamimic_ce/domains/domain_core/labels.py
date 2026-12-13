# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from __future__ import annotations

from collections.abc import Iterable
from enum import Enum
from typing import TypeVar

KeywordT = TypeVar("KeywordT", bound=Enum)


def first_named_member(label: str, priority: Iterable[KeywordT]) -> KeywordT | None:
    """Return the first member of `priority` whose string value occurs in `label`.

    Dataset labels are free text and can name several members ("MRI Ventilator").
    The caller owns the priority, because consumers resolve mixed labels differently.
    """
    return next((member for member in priority if str(member.value) in label), None)
