# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.


def resolve_source_collection(source_entity: str | None, type_: str | None) -> str | None:
    """Resolve Mongo collection; a statement name is not a collection fallback."""
    return source_entity or type_
