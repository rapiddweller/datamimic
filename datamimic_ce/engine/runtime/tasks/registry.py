"""Compose built-in task bindings in a fixed order, including in spawned workers."""

from collections.abc import Callable
from typing import TypeVar

from datamimic_ce.engine.dsl.api import Statement
from datamimic_ce.engine.io.api import DataSourcePagination
from datamimic_ce.engine.runtime.contexts.context import SetupContext
from datamimic_ce.engine.runtime.tasks.base.dispatch import create_task
from datamimic_ce.engine.runtime.tasks.base.task import Task
from datamimic_ce.engine.runtime.tasks.flow.branches.condition_task import ConditionTask
from datamimic_ce.engine.runtime.tasks.flow.branches.else_if_task import ElseIfTask
from datamimic_ce.engine.runtime.tasks.flow.branches.else_task import ElseTask
from datamimic_ce.engine.runtime.tasks.flow.branches.if_task import IfTask
from datamimic_ce.engine.runtime.tasks.flow.commands.assert_task import AssertTask
from datamimic_ce.engine.runtime.tasks.flow.commands.echo_task import EchoTask
from datamimic_ce.engine.runtime.tasks.flow.commands.execute_task import ExecuteTask
from datamimic_ce.engine.runtime.tasks.flow.loops.while_task import WhileTask
from datamimic_ce.engine.runtime.tasks.generate.task import GenerateTask
from datamimic_ce.engine.runtime.tasks.setup.database_task import DatabaseTask
from datamimic_ce.engine.runtime.tasks.setup.demographics_task import DemographicsTask
from datamimic_ce.engine.runtime.tasks.setup.generator_task import GeneratorTask
from datamimic_ce.engine.runtime.tasks.setup.include_task import IncludeTask
from datamimic_ce.engine.runtime.tasks.setup.memstore_task import MemstoreTask
from datamimic_ce.engine.runtime.tasks.setup.mongodb_task import MongoDBTask
from datamimic_ce.engine.runtime.tasks.setup.state_machine_task import StateMachineTask
from datamimic_ce.engine.runtime.tasks.values.reference.task import build_reference_task
from datamimic_ce.engine.runtime.tasks.values.scalar.element_task import ElementTask
from datamimic_ce.engine.runtime.tasks.values.scalar.key_task import KeyTask
from datamimic_ce.engine.runtime.tasks.values.structured.array_task import ArrayTask
from datamimic_ce.engine.runtime.tasks.values.structured.item_task import ItemTask
from datamimic_ce.engine.runtime.tasks.values.structured.list_task import ListTask
from datamimic_ce.engine.runtime.tasks.values.structured.nested_key_task import NestedKeyTask
from datamimic_ce.engine.runtime.tasks.values.variable.task import VariableTask

_S = TypeVar("_S", bound=Statement)


def _bind_task(statement_type: type[_S], factory: Callable[[_S], Task]) -> None:
    """Bind a task whose only input is the declaration."""

    def build(statement: _S, context: SetupContext, pagination: DataSourcePagination | None = None) -> Task:
        return factory(statement)

    create_task.register(statement_type, build)


def _bind_context_task(statement_type: type[_S], factory: Callable[[SetupContext, _S], Task]) -> None:
    """Pass the setup context to a task that does not take a page."""

    def build(statement: _S, context: SetupContext, pagination: DataSourcePagination | None = None) -> Task:
        return factory(context, statement)

    create_task.register(statement_type, build)


def _bind_paged_task(
    statement_type: type[_S], factory: Callable[[SetupContext, _S, DataSourcePagination | None], Task]
) -> None:
    """Keep the caller's page when constructing a key or variable."""

    def build(statement: _S, context: SetupContext, pagination: DataSourcePagination | None = None) -> Task:
        return factory(context, statement, pagination)

    create_task.register(statement_type, build)


_bind_task(GenerateTask.statement_type, GenerateTask)
_bind_task(MongoDBTask.statement_type, MongoDBTask)
_bind_task(DatabaseTask.statement_type, DatabaseTask)
_bind_task(IncludeTask.statement_type, IncludeTask)
_bind_task(MemstoreTask.statement_type, MemstoreTask)
_bind_task(ExecuteTask.statement_type, ExecuteTask)
_bind_paged_task(KeyTask.statement_type, KeyTask)
_bind_paged_task(VariableTask.statement_type, VariableTask)
_bind_context_task(NestedKeyTask.statement_type, NestedKeyTask)
_bind_task(ArrayTask.statement_type, ArrayTask)
create_task.register(build_reference_task)
_bind_context_task(ListTask.statement_type, ListTask)
_bind_context_task(ItemTask.statement_type, ItemTask)
_bind_task(IfTask.statement_type, IfTask)
_bind_task(ConditionTask.statement_type, ConditionTask)
_bind_task(WhileTask.statement_type, WhileTask)
_bind_task(DemographicsTask.statement_type, DemographicsTask)
_bind_task(ElseIfTask.statement_type, ElseIfTask)
_bind_task(ElseTask.statement_type, ElseTask)
_bind_task(EchoTask.statement_type, EchoTask)
_bind_task(AssertTask.statement_type, AssertTask)
_bind_context_task(ElementTask.statement_type, ElementTask)
_bind_task(GeneratorTask.statement_type, GeneratorTask)
_bind_task(StateMachineTask.statement_type, StateMachineTask)
