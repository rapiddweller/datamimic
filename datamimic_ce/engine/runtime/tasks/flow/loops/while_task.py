# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from datamimic_ce.engine.dsl.api import WhileStatement
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.tasks.base.task import CommonSubTask, GenSubTask
from datamimic_ce.errors import IssueCode, task_config_error


class WhileTask(GenSubTask):
    """Repeat the child statements while ``condition`` holds (evaluated against the current row).

    The body must mutate a value visible to the condition (a <variable>/namespace update, or a <key>
    read via its name) — otherwise the condition never changes and the loop is infinite. A mandatory
    ``max_iterations`` cap RAISES rather than silently stopping, so a non-terminating loop surfaces as
    an error instead of masking a defect.
    """

    statement_type = WhileStatement

    def __init__(self, statement: WhileStatement):
        self._statement = statement

    @property
    def statement(self) -> WhileStatement:
        return self._statement

    def execute(self, parent_context: GenIterContext) -> None:
        from datamimic_ce.engine.runtime.tasks.base.dispatch import create_task

        child_tasks = [create_task(child_stmt, parent_context.root) for child_stmt in self._statement.sub_statements]

        iterations = 0
        while parent_context.evaluate_python_expression(self._statement.condition):
            if iterations >= self._statement.max_iterations:
                raise task_config_error(
                    code=IssueCode.TASK_WHILE_MAX_ITERATIONS_EXCEEDED,
                    max_iterations=self._statement.max_iterations,
                    condition="configured condition",
                )
            # Side-effect loop: the body's <key>/<variable> mutate the row (current_product/variables),
            # so re-executing them per iteration advances the condition. Results are not accumulated.
            for child_task in child_tasks:
                if not isinstance(child_task, GenSubTask | CommonSubTask):
                    raise ValueError(f"Unexpected sub-task in <while>: {type(child_task)}")
                child_task.execute(parent_context)
            iterations += 1
