# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from abc import ABC, abstractmethod

from datamimic_ce.engine.dsl.api import ConditionStatement, GenerateStatement, Statement
from datamimic_ce.engine.runtime.contexts.context import Context, SetupContext
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext


class Task(ABC):
    """
    Super class of all tasks
    """

    @property
    @abstractmethod
    def statement(self) -> Statement:
        pass

    def pre_execute(self, ctx: Context) -> None:
        """Prepare state that must be initialized before task execution."""
        return None


class GenSubTask(Task, ABC):
    """
    Sub-task of GenerateTask
    """

    @abstractmethod
    def execute(self, ctx: GenIterContext) -> object:
        pass


class SetupSubTask(Task, ABC):
    """
    Sub-task of SetupTask
    """

    @abstractmethod
    def execute(self, ctx: SetupContext) -> object:
        pass


class CommonSubTask(Task, ABC):
    """
    Sub-task of SetupTask and GenerateTask
    """

    @abstractmethod
    def execute(self, ctx: SetupContext | GenIterContext) -> object:
        pass


def execute_row_task(
    task: GenSubTask | CommonSubTask, context: GenIterContext, products: dict[str, list]
) -> dict[str, list] | None:
    """Collect nested products only. A composite reference can also return a dictionary."""
    result = task.execute(context)
    if not isinstance(task.statement, GenerateStatement | ConditionStatement) or not isinstance(result, dict):
        return None
    for name, rows in result.items():
        products.setdefault(name, []).extend(rows)
    return result
