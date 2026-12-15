# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from datamimic_ce.engine.dsl.api import ValueKind, VariableStatement
from datamimic_ce.engine.io.api import DataSourcePagination
from datamimic_ce.engine.runtime.contexts.context import Context, SetupContext
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.scripting.evaluation import evaluate_source_template
from datamimic_ce.engine.runtime.tasks.base.task import CommonSubTask
from datamimic_ce.engine.runtime.tasks.sources.variable import (
    VariableSource,
    plan_variable_source,
)
from datamimic_ce.engine.runtime.tasks.values.construction.entity import create_entity_generator
from datamimic_ce.engine.runtime.tasks.values.key_variable_task import KeyVariableTask
from datamimic_ce.errors import (
    DomainError,
    UserErrorBase,
    entity_init_error,
)


class VariableTask(KeyVariableTask, CommonSubTask):
    statement_type = VariableStatement

    _source: VariableSource

    def __init__(
        self,
        ctx: SetupContext,
        statement: VariableStatement,
        pagination: DataSourcePagination | None,
    ):
        super().__init__(ctx, statement, pagination)
        self._source_script = ctx.source_scripted(statement.source_script)
        self._statement: VariableStatement = statement

        if self._mode is ValueKind.VARIABLE_SOURCE:
            self._source = plan_variable_source(ctx, statement, pagination, source_scripted=self._source_script)
        elif self._mode is ValueKind.ENTITY:
            # Create entity builder
            dataset = statement.dataset or ctx.default_dataset
            try:
                self._entity_generator = create_entity_generator(
                    ctx,
                    entity_name=self._expression,
                    dataset=dataset,
                    statement=statement,
                )
            except (UserErrorBase, DomainError):
                raise
            except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError) as error:
                raise entity_init_error(
                    var_name=statement.name,
                    entity="configured entity",
                    cause=type(error).__name__,
                ) from error

            self._mode = self.Mode.ENTITY_BUILDER
        else:
            self._prepare_scalar(ctx)

    @property
    def statement(self) -> VariableStatement:
        return self._statement

    def execute(self, ctx: Context) -> None:
        if self._mode is ValueKind.VARIABLE_SOURCE:
            value = self._source.read(ctx)
        elif self._mode == self.Mode.ENTITY_BUILDER:
            value = self._entity_generator.generate()
        else:
            value = self._generate_value(ctx)

        # evaluate data with source script
        if self._source_script:
            if self._mode is ValueKind.VARIABLE_SOURCE and self._source.supports_templates:
                # Default variable prefix and suffix
                setup_ctx = ctx
                while isinstance(setup_ctx, GenIterContext):
                    setup_ctx = setup_ctx.parent
                if not isinstance(setup_ctx, SetupContext):
                    raise ValueError(
                        f"<variable> '{self._statement.name}': expected a SetupContext at the root of the "
                        f"context chain, got {type(setup_ctx).__name__}"
                    )
                variable_prefix = self.statement.variable_prefix or setup_ctx.default_variable_prefix
                variable_suffix = self.statement.variable_suffix or setup_ctx.default_variable_suffix
                # Evaluate source script
                value = evaluate_source_template(ctx, value, variable_prefix, variable_suffix)
            else:
                raise ValueError("sourceScripted only support datasource CSV or JSON")

        value = self._convert_generated_value(value)

        # Add variable to context for later retrieving
        if isinstance(ctx, SetupContext):
            ctx.global_variables[self._statement.name] = value
        elif isinstance(ctx, GenIterContext):
            ctx.current_variables[self._statement.name] = value
