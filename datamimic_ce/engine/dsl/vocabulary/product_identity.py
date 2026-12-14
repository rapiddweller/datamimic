# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Resolve declared source names and captured product identity without opening a client."""

from typing import overload

from .constants.convention_constants import NAME_SEPARATOR


def capture_product_name(full_name: str) -> str:
    # The own name at every depth: Build and its expectations name a product so (#442 T4).
    return full_name.rsplit(NAME_SEPARATOR, 1)[-1].strip() if NAME_SEPARATOR in full_name else full_name


@overload
def resolve_source_entity(source_entity: str | None, type_: str | None, name: str) -> str: ...


@overload
def resolve_source_entity(source_entity: str | None, type_: str | None, name: None) -> str | None: ...


def resolve_source_entity(source_entity: str | None, type_: str | None, name: str | None) -> str | None:
    """Resolve read entity for SQL and memstore sources: sourceEntity, type, then name."""
    return source_entity or type_ or name
