# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field

from datamimic_ce.engine.dsl.model.generation.counts import GenerationCount, declared_count
from datamimic_ce.engine.dsl.model.generation.generate_model import GenerateModel
from datamimic_ce.engine.dsl.model.generation.timeseries import TimeSeriesConfig
from datamimic_ce.engine.dsl.statements.base.composite_statement import CompositeStatement
from datamimic_ce.engine.dsl.statements.base.statement import Statement
from datamimic_ce.engine.dsl.statements.values.scalar.key_statement import KeyStatement
from datamimic_ce.engine.dsl.targets import (
    EffectiveTargets,
    ExportDeclaration,
    ExportOperation,
    TableDeclaration,
    TargetClientIds,
    parse_consumer,
    resolve_target_client,
)
from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import (
    ATTR_COLUMNS,
    ATTR_COUNT,
    ATTR_CYCLIC,
    ATTR_DISTRIBUTION,
    ATTR_OFFSET,
    ATTR_SELECTOR,
    ATTR_SOURCE_SCRIPTED,
    ATTR_UNIQUE,
    ATTR_WEIGHT_COLUMN,
    ATTR_WHERE,
)
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import EL_GENERATE
from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution, declared_source_can_exhaust
from datamimic_ce.engine.dsl.vocabulary.product_identity import resolve_source_entity
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    PoolSelection,
    SourceDeclaration,
    SourceFileFormat,
    source_file_format_for,
)
from datamimic_ce.errors import IssueCode, operation_error


@dataclass(slots=True)
class _WriteTargets:
    """One effective set of spellings shared by validation, scheduling and invalidation."""

    spellings: EffectiveTargets
    _resolved: dict[str, tuple[str, ExportOperation | None]] = field(default_factory=dict, init=False)

    def bindings(self) -> Mapping[str, tuple[str, ExportOperation | None]]:
        # The supported Python accessor exposes the set, so callers may change it in place.
        if self._resolved.keys() != self.spellings:
            self._resolved.clear()
            self._resolved.update((raw, resolve_target_client(raw)) for raw in sorted(self.spellings))
        return self._resolved


class GenerateStatement(CompositeStatement):
    def __init__(self, model: GenerateModel, parent_stmt: Statement):
        name = model.name
        super().__init__(name, parent_stmt)
        self._count = model.count
        self._min_count = model.min_count
        self._max_count = model.max_count
        self._source = model.source
        self._source_declaration = SourceDeclaration(
            source_entity=model.source_entity,
            source_type=model.type,
            separator=model.separator,
            selector=model.selector,
            script=model.script,
            where=model.where,
            offset=model.offset or 0,
            columns=None if model.columns is None else GenerateModel.column_names(model.columns),
            source_scripted=model.source_scripted,
        )
        self._cyclic = model.cyclic
        self._unique = model.unique
        self._export_declaration = ExportDeclaration(
            name=name,
            entity_type=model.type,
            target_entity=model.target_entity,
            export_uri=model.export_uri,
            create_table=bool(model.create_table),
        )
        self._targets = _WriteTargets(parse_consumer(model.target))
        self._page_size = model.page_size
        self._mp = model.multiprocessing
        # Real type at the boundary (absent = RANDOM). <generate> accepts random/ordered/cumulated.
        self._distribution = SourceDistribution.coerce(model.distribution)
        self._weight_column = model.weight_column
        self._variable_prefix = model.variable_prefix
        self._variable_suffix = model.variable_suffix
        self._converter = model.converter
        self._num_process = model.num_process
        self._mp_platform = model.mp_platform
        self._start = model.start
        self._end = model.end
        self._interval = model.interval
        self._time_series: TimeSeriesConfig | None = None

    @property
    def name(self) -> str:
        if self._name is None:
            raise ValueError("Error while parsing element <generate>: 'name' cannot be None")
        return self._name

    @property
    def full_name(self) -> str:
        if self._full_name is None:
            raise ValueError("Error while parsing element <generate>: 'full_name' cannot be None")
        return self._full_name

    @property
    def count(self) -> str | None:
        return self._count

    def apply_factory_overrides(self, count: int) -> None:
        logger = logging.getLogger("DATAMIMIC")
        if self._count is not None:
            logger.warning("Count is not supported in factory mode")
            self._count = str(count)
        if len(self.targets) > 1:
            logger.warning("Targets are not supported in factory mode")
            self.restrict_targets(set())

    @property
    def unique(self) -> bool | None:
        return self._unique

    @property
    def declared_count(self) -> GenerationCount:
        # A time window counts series, defaults to one and never draws a range.
        if self._interval is not None and self._count is None:
            return 1
        return declared_count(self._count, self._min_count, self._max_count)

    @property
    def min_count(self) -> int | None:
        return self._min_count

    @property
    def max_count(self) -> int | None:
        return self._max_count

    @property
    def source(self) -> str | None:
        return self._source

    @property
    def source_declaration(self) -> SourceDeclaration:
        return self._source_declaration

    @property
    def export_declaration(self) -> ExportDeclaration:
        return self._export_declaration

    @property
    def cyclic(self) -> bool | None:
        return self._cyclic

    @property
    def offset(self) -> int:
        """Rows to skip at the start of the source; 0 when not set."""
        return self._source_declaration.offset

    @property
    def where(self) -> str | None:
        """The row condition of a file or memstore source; None keeps every row."""
        return self._source_declaration.where

    @property
    def columns(self) -> tuple[str, ...] | None:
        """The source columns copied to the output, in order; None copies all of them."""
        return self._source_declaration.columns

    @property
    def type(self) -> str | None:
        return self._source_declaration.source_type

    @property
    def source_entity(self) -> str | None:
        return self._source_declaration.source_entity

    @property
    def client_operations(self) -> tuple[tuple[str, ExportOperation], ...]:
        """Client operations sorted by their original spelling, excluding plain targets."""
        return tuple((name, op) for name, op in self._targets.bindings().values() if op is not None)

    @property
    def target_client_ids(self) -> TargetClientIds:
        """A plain client and a recognized operation on it name the same client."""
        return frozenset(name for name, _ in self._targets.bindings().values())

    @property
    def direct_keys(self) -> tuple[KeyStatement, ...]:
        """Keys and IDs of this product in declaration order, excluding nested scopes."""
        return tuple(child for child in self.sub_statements if isinstance(child, KeyStatement))

    @property
    def create_table(self) -> tuple[str, ...] | None:
        """The primary-key columns of the table this generate creates when it is missing: the names of its direct-child
        <id> elements, in order. None without createTable="true"."""
        if not self._export_declaration.create_table:
            return None
        return tuple(key.name for key in self.direct_keys if key.is_id)

    @property
    def table_declaration(self) -> TableDeclaration | None:
        """Only direct keys define the table, even when nested products reuse a name."""
        primary_key = self.create_table
        if primary_key is None:
            return None
        return TableDeclaration(
            name=self.name,
            entity=self.export_declaration.output_entity,
            primary_key=primary_key,
            typed_keys=tuple((key.name, key.type) for key in self.direct_keys if key.type is not None),
        )

    def create_table_problem(
        self, *, nested: bool, rdbms_clients: tuple[tuple[str, Dbms], ...]
    ) -> tuple[str, str] | None:
        """``(reason, migration)`` of the first statement rule a createTable breaks, None for a valid one or without
        it. ``rdbms_clients`` holds ``(clientId, dbms)`` of each database (RDBMS) client the caller knows. Build and
        the run run this same check before any database access."""
        primary_key = self.create_table
        if primary_key is None:
            return None
        if nested:
            return (
                "a nested generate runs once for each parent row, so it cannot create its table once",
                "move createTable to a root <generate> that writes the table",
            )
        client_ids = self.target_client_ids
        targets = [dbms for client, dbms in rdbms_clients if client in client_ids]
        if not targets:
            return (
                "the generate has no database (RDBMS) client target to create the table in",
                "add a <database> client target such as db or db.upsert, or remove createTable",
            )
        if refused := sorted(dbms.value for dbms in targets if not dbms.creates_tables):
            return (
                f"createTable supports {', '.join(d.value for d in Dbms if d.creates_tables)}, "
                f"not {', '.join(refused)}",
                "create the table outside DATAMIMIC and remove createTable",
            )
        changing = [
            f"{client}.{operation.value}"
            for client, operation in self.client_operations
            if operation in (ExportOperation.UPDATE, ExportOperation.DELETE)
        ]
        if changing:
            return (
                f"{', '.join(changing)} changes existing rows, so a table that createTable creates would be empty",
                "use createTable with an insert (db) or upsert (db.upsert) target",
            )
        if not primary_key:
            return (
                "createTable needs an <id> for the primary key",
                "write each primary-key field as <id> instead of <key>; several <id> make a composite key",
            )
        return None

    @property
    def is_statement_operation(self) -> bool:
        """Whether a target is a source-free ``clear`` or ``drop``, which runs once instead of generating rows."""
        return any(operation.is_statement_operation for _, operation in self.client_operations)

    @property
    def operation_target(self) -> str:
        """The clear or drop targets as written for a message, for example ``db.clear``."""
        return ", ".join(f"{client}.{operation.value}" for client, operation in self.client_operations)

    @property
    def delete_target(self) -> str | None:
        """The delete targets as written for a message, for example ``db.delete``; None without one."""
        names = [
            f"{client}.delete" for client, operation in self.client_operations if operation is ExportOperation.DELETE
        ]
        return ", ".join(names) or None

    @property
    def needs_selector_source_count(self) -> bool:
        return bool(self._source_declaration.selector) and self.declared_count is None

    @property
    def file_format(self) -> SourceFileFormat | None:
        """Only recognized file sources can supply a file length for this declaration."""
        if self.source is None:
            return None
        return source_file_format_for(EL_GENERATE, self.source, self.type)

    @property
    def pool_selection(self) -> PoolSelection | None:
        """Ordered reads need no seeded draw unless distinctness requires the full pool."""
        weight = self.weight_column
        if weight is not None and self.file_format is not SourceFileFormat.WEIGHTED_ENTITY_CSV:
            weight = None
        if not self.distribution.needs_whole_pool(self.unique) and weight is None:
            return None
        return PoolSelection(self.distribution, self.unique, self.cyclic, weight)

    @property
    def memstore_source_entity(self) -> str | None:
        """A file binding takes precedence over a store with the same name."""
        if self.source is None or self.file_format is not None:
            return None
        return resolve_source_entity(self.source_entity, self.type, self.name)

    @property
    def rows_per_count(self) -> int:
        """One unit of count produces one row or one complete time series."""
        series = self.get_time_series_config()
        return 1 if series is None else series.row_count(1)

    @property
    def source_exhaustible(self) -> bool:
        """Whether consuming a physical row removes it from the available supply."""
        return (
            self.source is not None
            and declared_source_can_exhaust(self.distribution, cyclic=self.cyclic, weight_column=self.weight_column)
            is True
        )

    def weighted_entity_problem(self) -> tuple[str, str] | None:
        """Return the first attribute and reason that prevent a weighted draw."""
        if self.source is None:
            return None
        if self.file_format is not SourceFileFormat.WEIGHTED_ENTITY_CSV:
            if self.weight_column is not None:
                return ATTR_WEIGHT_COLUMN, "sets weightColumn, which applies to a .wgt.ent.csv source only"
            return None
        if self.weight_column is None:
            return ATTR_WEIGHT_COLUMN, "requires the weightColumn attribute"
        if self.count is None:
            return ATTR_COUNT, "requires an explicit count: the draw has no end of its own"
        if self.distribution is not SourceDistribution.RANDOM:
            return ATTR_DISTRIBUTION, "draws by weight: remove distribution, it cannot select another order"
        ignored = (
            (ATTR_UNIQUE, bool(self.unique)),
            (ATTR_CYCLIC, bool(self.cyclic)),
            (ATTR_OFFSET, bool(self.offset)),
            (ATTR_WHERE, self.where is not None),
            (ATTR_COLUMNS, self.columns is not None),
            # Only an explicit sourceScripted conflicts with a weighted draw.
            (ATTR_SOURCE_SCRIPTED, bool(self._source_declaration.source_scripted)),
        )
        for attribute, is_set in ignored:
            if is_set:
                return attribute, f"draws by weight: the draw ignores {attribute}"
        return None

    @property
    def blank_selector_attribute(self) -> str | None:
        """``selector`` when it is given but blank: it then holds no query (#397)."""
        return ATTR_SELECTOR if self._source_declaration.blank_selector_attribute else None

    def validate_write_intent(
        self,
        *,
        nested: bool,
        source_is_database: bool,
        configured_clients: Mapping[str, Dbms | None] | None,
    ) -> None:
        """Check the effective write before reading rows or dispatching a one-time operation.

        Supply a mapping for live one-time operations and original createTable targets.
        An empty mapping proves no such client exists. A client with no Dbms is non-relational.
        None omits the binding check for shape-only checks or a previously validated table.
        """
        if self.is_statement_operation:
            self.validate_statement_operation(
                nested=nested, configured_clients=None if configured_clients is None else tuple(configured_clients)
            )
            return
        self.validate_delete(source_is_database=source_is_database)
        if self._export_declaration.create_table and configured_clients is not None:
            self.validate_create_table(
                nested=nested,
                rdbms_clients=tuple((client, dbms) for client, dbms in configured_clients.items() if dbms is not None),
            )

    def validate_statement_operation(self, *, nested: bool, configured_clients: tuple[str, ...] | None = None) -> None:
        """Check a one-time operation. Only execution can supply the live client names."""
        problem = self.operation_intent_problem(nested=nested)
        if problem is None and configured_clients is not None:
            for client, _ in self.client_operations:
                if client not in configured_clients:
                    problem = (
                        f"target client '{client}' is not configured",
                        f"define a database client with id '{client}' before using this target",
                    )
                    break
        if problem is not None:
            reason, migration = problem
            raise operation_error(
                code=IssueCode.OPERATION_INTENT_INVALID,
                target=self.operation_target,
                reason=reason,
                migration=migration,
            )

    def validate_delete(self, *, source_is_database: bool) -> None:
        """Reject an unqualified database delete before execution or target isolation."""
        problem = self.delete_intent_problem(source_is_database=source_is_database)
        if problem is not None:
            reason, migration = problem
            raise operation_error(
                code=IssueCode.OPERATION_INTENT_INVALID, target=self.delete_target, reason=reason, migration=migration
            )

    def validate_create_table(self, *, nested: bool, rdbms_clients: tuple[tuple[str, Dbms], ...]) -> None:
        """Validate the authored table and target combination before targets can be stripped."""
        problem = self.create_table_problem(nested=nested, rdbms_clients=rdbms_clients)
        if problem is not None:
            reason, migration = problem
            raise operation_error(
                code=IssueCode.OPERATION_CREATE_TABLE_INVALID, target=self.name, reason=reason, migration=migration
            )

    def delete_intent_problem(self, *, source_is_database: bool) -> tuple[str, str] | None:
        """``(reason, migration)`` when a ``delete`` would remove everything its database source reads, None otherwise.

        A file source lists the rows to delete and a generated row deletes by its own keys: neither needs a selector."""
        # The source reader treats a blank selector as absent and reads the whole entity.
        if not source_is_database or self.delete_target is None:
            return None
        if self._source_declaration.selector is not None and self.blank_selector_attribute is None:
            return None
        return (
            "delete reads a database source without a selector, so it removes every row the source returns",
            "add a selector that selects the rows to delete, or use clientId.clear or clientId.drop to remove all",
        )

    def operation_intent_problem(self, *, nested: bool) -> tuple[str, str] | None:
        """``(reason, migration)`` of the first rule a clear or drop breaks (BC-4.0-016), None for a valid one-time
        statement. The runtime and bounded authoring run this same check."""
        if nested:
            return (
                "clear and drop are root-only operations and cannot run in a nested context",
                "move the operation to the root <setup> scope",
            )
        if not self.target_entity or not self.target_entity.strip():
            return (
                "clear and drop require explicit targetEntity",
                "set targetEntity to the table or collection to mutate",
            )
        present = {
            "children": bool(self.sub_statements),
            "count": any(value is not None for value in (self._count, self._min_count, self._max_count)),
            "createTable": self._export_declaration.create_table,
            "interval": any(value is not None for value in (self._start, self._end, self._interval)),
            "otherTargets": len(self.targets) > 1,
            "script": self.script is not None,
            "selector": self._source_declaration.selector is not None,
            "source": self._source is not None,
            "sourceEntity": self.source_entity is not None,
        }
        forbidden = sorted(name for name, found in present.items() if found)
        if forbidden:
            return (
                f"clear and drop are source-free one-time operations; forbidden attributes: {', '.join(forbidden)}",
                "remove source, selectors, count, keys/children, scripts, and additional targets",
            )
        return None

    @property
    def target_entity(self) -> str | None:
        return self._export_declaration.target_entity

    @property
    def separator(self) -> str | None:
        return self._source_declaration.separator

    @property
    def targets(self) -> set[str]:
        return self._targets.spellings

    def restrict_targets(self, allowed: EffectiveTargets) -> None:
        self._targets = _WriteTargets(self.targets & allowed)

    @property
    def page_size(self) -> int | None:
        return self._page_size

    @property
    def multiprocessing(self) -> bool | None:
        return self._mp

    @property
    def export_uri(self) -> str | None:
        return self._export_declaration.export_uri

    @property
    def distribution(self) -> SourceDistribution:
        return self._distribution

    @property
    def weight_column(self) -> str | None:
        """The weight column of a .wgt.ent.csv source; None when the statement sets none."""
        return self._weight_column

    @property
    def variable_prefix(self) -> str | None:
        return self._variable_prefix

    @property
    def variable_suffix(self) -> str | None:
        return self._variable_suffix

    @property
    def converter(self) -> str | None:
        return self._converter

    @property
    def num_process(self) -> int | None:
        return self._num_process

    @num_process.setter
    def num_process(self, value: int | None) -> None:
        self._num_process = value

    @property
    def script(self) -> str | None:
        return self._source_declaration.script

    @property
    def mp_platform(self) -> str | None:
        return self._mp_platform

    @property
    def start(self) -> str | None:
        return self._start

    @property
    def end(self) -> str | None:
        return self._end

    @property
    def interval(self) -> str | None:
        return self._interval

    def get_time_series_config(self) -> TimeSeriesConfig | None:
        """Parsed ``start``/``end``/``interval``; ``None`` when not in time-series mode.

        Callers branch on the result instead of inspecting ``interval`` directly,
        so the predicate and the parsing live in one place.
        """
        if self._interval is None:
            return None
        # GenerateModel validator guarantees start and end are non-None when interval is.
        assert self._start is not None and self._end is not None
        if self._time_series is None:
            self._time_series = TimeSeriesConfig.parse(self._start, self._end, self._interval)
        return self._time_series
