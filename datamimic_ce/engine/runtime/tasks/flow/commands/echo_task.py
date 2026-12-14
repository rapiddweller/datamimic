# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

import re

from datamimic_ce.engine.dsl.api import EchoStatement
from datamimic_ce.engine.runtime.contexts.context import Context
from datamimic_ce.engine.runtime.logging import logger
from datamimic_ce.engine.runtime.tasks.base.task import CommonSubTask
from datamimic_ce.errors import IssueCode, task_warning


class EchoTask(CommonSubTask):
    """
    Print the value inside an echo tag to the INFO logger.
    """

    statement_type = EchoStatement

    def __init__(self, statement: EchoStatement):
        self._statement = statement

    def execute(self, ctx: Context) -> None:
        _value = self.statement.value
        if _value is None:
            logger.info("Echo - ")
            return
        #  check _value contain {} or not, evaluate data if true
        if re.search(r"{.*?}", _value):
            # if _value contain ' or " then add escaped character before it
            escaped_text = _value.replace("'", "\\'").replace('"', '\\"')
            try:
                # evaluate echo value before logging
                evaluated_value = ctx.evaluate_python_expression(f"f'{escaped_text}'")
                logger.info(f"Echo - {evaluated_value}")
            except Exception as err:
                # An <echo> is diagnostic output - a broken placeholder must never kill the run.
                task_warning(
                    code=IssueCode.ECHO_PLACEHOLDER_UNRESOLVED, value=_value, error_clause=f" ({type(err).__name__})"
                )
        else:
            logger.info(f"Echo - {_value}")

    @property
    def statement(self) -> EchoStatement:
        return self._statement
