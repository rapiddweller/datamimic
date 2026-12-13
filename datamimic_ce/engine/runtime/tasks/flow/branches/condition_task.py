# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from datamimic_ce.engine.dsl.api import ConditionBranchStatement, ConditionStatement
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.tasks.base.dispatch import create_task
from datamimic_ce.engine.runtime.tasks.base.task import CommonSubTask, GenSubTask, execute_row_task


class ConditionTask(GenSubTask):
    statement_type = ConditionStatement

    def __init__(self, statement: ConditionStatement):
        self._statement = statement

    @property
    def statement(self) -> ConditionStatement:
        return self._statement

    def execute(self, parent_context: GenIterContext) -> dict[str, list] | None:
        for branch in self.statement.sub_statements:
            if not isinstance(branch, ConditionBranchStatement):
                raise ValueError(f"Expected a condition branch, got {type(branch)}")
            expression = branch.condition
            if expression is not None and not parent_context.evaluate_python_expression(expression):
                continue

            # Dispatch only the first match, including any registered branch override.
            task = create_task(branch, parent_context.root)
            if not isinstance(task, GenSubTask):
                raise ValueError(f"Generate sub-task expected, but got {type(task)}")
            result = task.execute(parent_context)
            return result if isinstance(result, dict) else None
        return None


class BranchTask(GenSubTask):
    statement_type = ConditionBranchStatement

    def __init__(self, statement: ConditionBranchStatement):
        self._statement = statement

    @property
    def statement(self) -> ConditionBranchStatement:
        return self._statement

    def execute(self, parent_context: GenIterContext) -> dict[str, list]:
        tasks = [create_task(child, parent_context.root) for child in self.statement.sub_statements]
        owner = self.statement.parent_stmt
        if isinstance(owner, ConditionStatement):
            owner.add_executed_statement(self.statement)

        products: dict[str, list] = {}
        for task in tasks:
            if not isinstance(task, GenSubTask | CommonSubTask):
                raise ValueError(f"Common sub-task expected, but got {type(task)}")
            execute_row_task(task, parent_context, products)
        return products
