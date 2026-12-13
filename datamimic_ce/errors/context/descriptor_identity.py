# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.

from __future__ import annotations

import ntpath
from contextlib import AbstractContextManager
from contextvars import ContextVar, Token
from pathlib import PurePosixPath, PureWindowsPath
from types import TracebackType

_DESCRIPTOR_STACK: ContextVar[tuple[str, ...]] = ContextVar("dm_descriptor_stack", default=())


def get_descriptor_stack() -> tuple[str, ...]:
    """The active descriptor scopes, beginning with the entry."""
    return _DESCRIPTOR_STACK.get()


def get_descriptor_name() -> str | None:
    """Return the active descriptor name when in a descriptor scope."""
    stack = get_descriptor_stack()
    return stack[-1] if stack else None


class _DescriptorScope(AbstractContextManager[None]):
    def __init__(self, name: str | None) -> None:
        self._name = logical_descriptor_name(name)
        self._token: Token[tuple[str, ...]] | None = None

    def __enter__(self) -> None:
        stack = get_descriptor_stack()
        if self._name is None:
            stack = ()
        elif not stack or self._name != stack[-1]:
            stack = (*stack, self._name)
        self._token = _DESCRIPTOR_STACK.set(stack)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._token is not None:
            _DESCRIPTOR_STACK.reset(self._token)
            self._token = None


def descriptor_scope(name: str | None) -> AbstractContextManager[None]:
    """Reset descriptor context without contextlib rewriting frozen exceptions."""
    return _DescriptorScope(name)


def logical_descriptor_name(name: str | None) -> str | None:
    if name is None:
        return None
    path = PureWindowsPath(name) if ntpath.sep in name else PurePosixPath(name)
    return path.name if path.is_absolute() else name
