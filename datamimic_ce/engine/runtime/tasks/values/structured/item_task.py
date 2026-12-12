# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from datamimic_ce.engine.dsl.api import ItemStatement
from datamimic_ce.engine.runtime.contexts.context import SetupContext
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.scripting.evaluation import evaluate_condition_value
from datamimic_ce.engine.runtime.tasks.base.dispatch import create_task
from datamimic_ce.engine.runtime.tasks.base.task import GenSubTask
from datamimic_ce.engine.runtime.tasks.values.scalar.element_task import ElementTask


class ItemTask(GenSubTask):
    statement_type = ItemStatement

    def __init__(
        self,
        ctx: SetupContext,
        statement: ItemStatement,
    ):
        self._statement = statement

        # Not apply pagination for sub-statement
        self._sub_tasks = [create_task(child_stmt, ctx) for child_stmt in statement.sub_statements]

    @property
    def statement(self) -> ItemStatement:
        return self._statement

    def execute(self, parent_context: GenIterContext):
        """
        Generate data for element "item"
        :param parent_context:
        :return:
        """
        # check condition to enable or disable element, default True
        condition = evaluate_condition_value(parent_context, self._statement.name, self._statement.condition)
        if condition:
            result = {}
            for sub_task in self._sub_tasks:
                ctx = GenIterContext(parent_context, "temp_item_name")
                # Create sub-context for each item generation
                # ItemTask generate product and apend to ctx.current_product
                if isinstance(sub_task, ElementTask):
                    result.update(sub_task.generate_xml_attribute(ctx))
                else:
                    if not isinstance(sub_task, GenSubTask):
                        raise ValueError(f"Generate sub-task expected, but got {type(sub_task)}")
                    sub_task.execute(ctx)
                    # Add sub-element of item to result dict
                    result.update(ctx.current_product)
            parent_context.add_current_product_field("temp_item_name", result)
