# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from __future__ import annotations

from datamimic_ce.errors import DomainErrorCode
from datamimic_ce.errors.base import DomainError


def validate_count(count: int, request_hash: str) -> None:
    """Reject a negative domain use-case count with the portable invalid-count error."""
    if count < 0:
        raise DomainError(
            code=DomainErrorCode.INVALID_COUNT,
            message="Count must be non-negative",
            hint="Provide a count >= 0",
            path="/count",
            request_hash=request_hash,
        )
