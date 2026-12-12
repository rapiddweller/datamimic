# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com
import copy
import os
import pickle
from io import BytesIO

import dill

from datamimic_ce.engine.dsl.api import (
    DATA_TYPE_BINARY,
    DATA_TYPE_BOOL,
    DATA_TYPE_DECIMAL,
    DATA_TYPE_FLOAT,
    DATA_TYPE_INT,
    DATA_TYPE_STRING,
    ConditionStatement,
    GenerateStatement,
    KeyStatement,
    iter_generate_statements,
)
from datamimic_ce.engine.dsl.targets import resolve_target_entity
from datamimic_ce.engine.io.api import (
    ClientConfig,
    ColumnKind,
    DataSourcePagination,
    ExportSession,
    Memstore,
    SourceBindings,
    SourceScope,
    column_accepts,
    column_kind_of_type,
    prepare_worker_transfer,
    restore_client_reference,
    restore_worker_sources,
)
from datamimic_ce.engine.io.contracts import ExecutedExport
from datamimic_ce.engine.runtime.contexts.context import SetupContext, WorkerContextPayload
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.contexts.products import (
    GenerationResult,
    NestedExport,
    TotalRowBudget,
)
from datamimic_ce.engine.runtime.logging import gen_timer, logger, setup_logger
from datamimic_ce.engine.runtime.scripting.evaluation import evaluate_source_template
from datamimic_ce.engine.runtime.storage.memstore_manager import MemstoreManager
from datamimic_ce.engine.runtime.tasks.base.dispatch import create_task
from datamimic_ce.engine.runtime.tasks.base.task import CommonSubTask, GenSubTask
from datamimic_ce.engine.runtime.tasks.generate.export_order import export_product_by_page
from datamimic_ce.engine.runtime.tasks.sources.chunk_source_reader import ChunkSourceReader
from datamimic_ce.engine.runtime.tasks.sources.length import forget_written_source_lengths
from datamimic_ce.engine.runtime.tasks.values.construction.converters import create_converter_list
from datamimic_ce.errors import IssueCode, operation_error

# The DSL key type= values are runtime-side: IO may not import DSL vocabulary (REQUIRES-COMPLETE), so the seam is here.
_KEY_TYPE_KINDS = {
    DATA_TYPE_STRING: ColumnKind.TEXT,
    DATA_TYPE_INT: ColumnKind.INTEGER,
    DATA_TYPE_FLOAT: ColumnKind.FLOAT,
    DATA_TYPE_DECIMAL: ColumnKind.DECIMAL,
    DATA_TYPE_BOOL: ColumnKind.BOOLEAN,
    DATA_TYPE_BINARY: ColumnKind.BINARY,
}


def _create_table_columns(stmt: GenerateStatement, rows: list[dict[str, object]]) -> tuple[tuple[str, ColumnKind], ...]:
    """The createTable columns: each field of the first written rows in first-seen order, typed by its key's type=,
    else by its non-null values. Fails with I984 when a column has no type or mixed types, or a primary-key field is
    missing."""
    declared = {
        child.name: _KEY_TYPE_KINDS[child.type]
        for child in stmt.sub_statements
        if isinstance(child, KeyStatement) and child.type is not None
    }
    columns: dict[str, ColumnKind] = {}
    reason = None
    for name in (field for row in rows for field in row):
        if name in columns:
            continue
        kind = declared.get(name)
        if kind is None:
            values = [row[name] for row in rows if row.get(name) is not None]
            kinds = {column_kind_of_type(type(value)) for value in values}
            if len(kinds) > 1:
                reason = f"column '{name}' holds values of more than one type in the first written rows"
                break
            kind = next(iter(kinds), None)
            if kind is None:
                held = f"a {type(values[0]).__name__} value" if values else "only null values"
                reason = f"column '{name}' holds {held} in the first written rows, so its type is unknown"
                break
        columns[name] = kind
    missing = [name for name in stmt.create_table or () if name not in columns]
    if reason is None and missing:
        reason = f"the primary-key column(s) {', '.join(missing)} are not in the written rows"
    if reason is not None:
        raise operation_error(
            code=IssueCode.OPERATION_CREATE_TABLE_INVALID,
            target=stmt.name,
            reason=reason,
            migration="set type= (string, int, float, decimal, bool or binary) on the <key> of that column, and "
            "write each primary-key column in every row",
        )
    return tuple(columns.items())


class GenerateWorker:
    """
    Worker class for generating and exporting data by page in single process.
    """

    @staticmethod
    def run_statement_operation(stmt: GenerateStatement, root_context: SetupContext) -> dict[str, list]:
        """Dispatch a source-free ``clear`` or ``drop`` once. The statement carries no rows, so the product is
        registered empty, as for count 0, and its exporter performs the operation on the target entity."""
        logger.info(f"Executing one-time operations for statement '{stmt.full_name}'")
        result: dict[str, list] = {stmt.full_name: []}
        # A session of its own: the shared one belongs to the row-producing generates (their worker id names the
        # buffered files they finalize), and a clear or drop writes none.
        session = root_context.open_export_session(None)
        export = session.register(
            stmt.full_name,
            str(id(stmt)),
            resolve_target_entity(stmt.target_entity, None, stmt.name),
            stmt.export_uri,
            stmt.targets,
        )
        export_product_by_page(NestedExport(stmt, export, []), session, statement_operation=True)
        return result

    @staticmethod
    def serialize_worker_context(context: SetupContext) -> WorkerContextPayload:
        bindings, lookup = prepare_worker_transfer(context.sources)
        projected = context.worker_projection()
        namespace_functions = {key: value for key, value in projected.namespace.items() if callable(value)}
        for key in namespace_functions:
            projected.namespace.pop(key)
        generators = projected.generators
        projected.generators = {}

        # Each of the three serialized graphs owns independent driver references.
        # The main graph keeps the parent token; the other graphs receive distinct
        # transfer tokens so one worker scope can own and track all of them.
        descriptors: dict[int, ClientConfig] = {token: bindings.descriptors[token] for token in bindings.names.values()}
        next_token = max(bindings.descriptors, default=-1) + 1

        def dump_graph(value: object, *, context_graph: bool = False) -> bytes:
            stream = BytesIO()
            graph_tokens: dict[int, int] = {}

            class ClientReferencePickler(dill.Pickler):
                def persistent_id(self, obj: object) -> object | None:
                    nonlocal next_token

                    if isinstance(obj, SourceScope):
                        return ("source-scope",)
                    token = lookup(obj)
                    if token is None:
                        return None
                    if token not in graph_tokens:
                        graph_tokens[token] = token if context_graph else next_token
                        if not context_graph:
                            next_token += 1
                        descriptors[graph_tokens[token]] = bindings.descriptors[token]
                    return ("descriptor-client", graph_tokens[token])

            ClientReferencePickler(
                stream,
                protocol=dill.settings["protocol"],
                byref=dill.settings["byref"],
                fmode=dill.settings["fmode"],
                recurse=dill.settings["recurse"],
            ).dump(value)
            return stream.getvalue()

        return WorkerContextPayload(
            task_id=context.task_id,
            context=dump_graph(projected, context_graph=True),
            namespace_functions=dump_graph(namespace_functions),
            generators=dump_graph(generators),
            source_bindings=SourceBindings(descriptors=descriptors, names=bindings.names),
        )

    @staticmethod
    def deserialize_worker_context(payload: WorkerContextPayload) -> SetupContext:
        memstores: MemstoreManager

        def lookup_memstore(name: str) -> Memstore | None:
            # The live manager is part of the context graph.
            return memstores.find_memstore(name)

        sources = restore_worker_sources(payload.task_id, payload.source_bindings, lookup_memstore)

        def load_graph(blob: bytes, sources: SourceScope) -> object:
            class ClientReferenceUnpickler(dill.Unpickler):
                def persistent_load(self, persistent_id: object) -> object:
                    if persistent_id == ("source-scope",):
                        return sources
                    if (
                        isinstance(persistent_id, tuple)
                        and len(persistent_id) == 2
                        and persistent_id[0] == "descriptor-client"
                        and type(persistent_id[1]) is int
                    ):
                        return restore_client_reference(sources, persistent_id[1])
                    raise pickle.UnpicklingError(f"Unknown descriptor client reference: {persistent_id!r}")

            return ClientReferenceUnpickler(BytesIO(blob)).load()

        try:
            context_object = load_graph(payload.context, sources)
            if not isinstance(context_object, SetupContext):
                raise pickle.UnpicklingError("Worker context graph did not contain SetupContext")
            memstores = context_object.memstore_manager
            namespace_functions = load_graph(payload.namespace_functions, sources)
            if not isinstance(namespace_functions, dict):
                raise pickle.UnpicklingError("Worker namespace graph did not contain a mapping")
            generators = load_graph(payload.generators, sources)
            if not isinstance(generators, dict):
                raise pickle.UnpicklingError("Worker generators graph did not contain a mapping")
            for token in payload.source_bindings.names.values():
                restore_client_reference(sources, token)
            context_object.namespace.update(namespace_functions)
            context_object.generators = generators
        except BaseException as error:
            sources.__exit__(type(error), error, error.__traceback__)
            raise
        return context_object

    @staticmethod
    def generate_and_export_data_by_chunk(
        context: SetupContext | GenIterContext,
        stmt: GenerateStatement,
        worker_id: int,
        chunk_start: int,
        chunk_end: int,
        page_size: int,
    ) -> GenerationResult:
        """
        Generate and export data by page in a single process.

        :param context: SetupContext or GenIterContext instance.
        :param stmt: GenerateStatement instance.
        :param worker_id: Worker ID.
        :param chunk_start: Start index of chunk.
        :param chunk_end: End index of chunk.
        :param page_size: Size of each page.
        """

        # Determine chunk data range, like (0, 1000), (1000, 2000), etc.
        index_chunk = [(i, min(i + page_size, chunk_end)) for i in range(chunk_start, chunk_end, page_size)]

        result = GenerationResult()
        # One finite selection scope per generate invocation, shared by all its pages.
        unique_cursors: dict = {}

        root_context = context.root
        export_session = root_context.export_session
        if export_session is None:
            export_session = root_context.open_export_session(worker_id)
            root_context.export_session = export_session
        export = export_session.register(
            full_name=stmt.full_name,
            product_name=resolve_target_entity(stmt.target_entity, None, stmt.name),
            export_uri=stmt.export_uri,
            targets=stmt.targets,
            execution_id=str(id(stmt)),
        )

        result.record_export(export, worker_id)

        memstore_slots: dict[GenerateStatement, int] = {}
        capture_rows = isinstance(context, GenIterContext) or root_context.test_mode
        if isinstance(context, SetupContext):
            memstore_slots = {
                producer: slot
                for slot, producer in enumerate(iter_generate_statements(stmt))
                if any(root_context.memstore_manager.contain(target) for target in producer.targets)
            }

        # The create-table policy keeps this generate in one process, so the first page creates the table once per run.
        primary_key = stmt.create_table
        table_columns: dict[str, ColumnKind] | None = None

        # Chunk-scoped source reader: loads + orders the source once per chunk and hands
        # each page its window (see ChunkSourceReader) — the worker only iterates pages.
        source_reader = ChunkSourceReader(context, stmt, chunk_start, chunk_end)

        # Generate and consume product by page
        for page_index, page_tuple in enumerate(index_chunk):
            page_info = f"{page_index + 1}/{len(index_chunk)}"
            logger.debug(f"Worker {worker_id} processing page {page_info}")
            page_start, page_end = page_tuple
            with gen_timer(
                "generate", root_context.report_logging, stmt.full_name, isinstance(context, GenIterContext)
            ) as timer_result:
                # Generate product
                result_dict = GenerateWorker._generate_product_by_page_in_single_process(
                    context, stmt, page_start, page_end, worker_id, source_reader, unique_cursors
                )
                timer_result["records_count"] = len(result_dict[stmt.full_name])
                result.produced_rows += len(result_dict[stmt.full_name])

            with gen_timer(
                "export", root_context.report_logging, stmt.full_name, isinstance(context, GenIterContext)
            ) as timer_result:
                timer_result["records_count"] = len(result_dict[stmt.full_name])
                # Export product by page. A NESTED generate (GenIterContext) defers to the enclosing
                # statement's page export, which writes the parent's rows first and then recurses into
                # the children - exporting here would land child rows
                # in the DB before their parent exists and break child->parent FK constraints.
                if isinstance(context, GenIterContext):
                    context.pending_exports.append(
                        NestedExport(stmt, export, result_dict[stmt.full_name], result_dict.nested_exports)
                    )
                else:
                    rows = result_dict[stmt.full_name]
                    if primary_key is not None and rows and table_columns is None:
                        table_columns = GenerateWorker._create_tables(
                            root_context, export_session, export, stmt, primary_key, rows
                        )
                    elif table_columns is not None:
                        GenerateWorker._assert_table_columns(stmt, table_columns, rows)
                    export_product_by_page(NestedExport(stmt, export, rows, result_dict.nested_exports), export_session)
                    if memstore_slots:
                        result.collect_memstore_rows(
                            NestedExport(stmt, export, rows, result_dict.nested_exports), memstore_slots
                        )
                    forget_written_source_lengths(root_context, stmt.targets)
                result.merge_exports(result_dict)

            # Name-based captures are needed for Build and for row-local child expressions,
            # while ordinary outer runs transport only the per-producer memstore rows.
            if capture_rows:
                for key, rows in result_dict.items():
                    result.setdefault(key, []).extend(rows)

        return result

    @staticmethod
    def _create_tables(
        context: SetupContext,
        export_session: ExportSession,
        export: ExecutedExport,
        stmt: GenerateStatement,
        primary_key: tuple[str, ...],
        rows: list[dict[str, object]],
    ) -> dict[str, ColumnKind]:
        """Create the createTable table in each RDBMS target from the first written rows, before they are written;
        the column kinds by name. Build also records DDL for each planned target, including private SQLite writes."""
        columns = _create_table_columns(stmt, rows)
        entity = resolve_target_entity(stmt.target_entity, stmt.type, stmt.name)
        capture = context.bounded_generation(stmt)
        planned = export_session.create_tables(
            str(id(stmt)), export, entity, columns, primary_key, capture.table_clients if capture else ()
        )
        if capture is not None:
            capture.planned_tables.extend(planned)
        return dict(columns)

    @staticmethod
    def _assert_table_columns(
        stmt: GenerateStatement, table_columns: dict[str, ColumnKind], rows: list[dict[str, object]]
    ):
        """Fail with OPERATION_TABLE_DRIFT when a later page writes a field that the first page did not write, or a
        value its column cannot hold: only the first page's fields and types were checked against the table (created
        or existing), so the later field or type is unproven. The message names no row value."""
        target = resolve_target_entity(stmt.target_entity, stmt.type, stmt.name)
        extra = sorted({field for row in rows for field in row} - table_columns.keys())
        if extra:
            raise operation_error(
                code=IssueCode.OPERATION_TABLE_DRIFT,
                target=target,
                difference=f"a later page writes the field(s) {', '.join(extra)}, which the first page did not write; "
                "createTable checks the table against the first page only, whether it created the table or found it, "
                "so write each field in the first page, for example with a default value",
            )
        for row in rows:
            for name, value in row.items():
                kind = None if value is None else column_kind_of_type(type(value))
                if kind is not None and not column_accepts(table_columns[name], kind):
                    raise operation_error(
                        code=IssueCode.OPERATION_TABLE_DRIFT,
                        target=target,
                        difference=f"a later page writes a {kind.value} value to column {name}, which the first page "
                        f"wrote as {table_columns[name].value}; createTable checks the column type against the "
                        "first page only, so give the <key> a type= or make every page write the same type",
                    )

    @staticmethod
    def _generate_product_by_page_in_single_process(
        context: SetupContext | GenIterContext,
        stmt: GenerateStatement,
        page_start: int,
        page_end: int,
        worker_id: int,
        source_reader: ChunkSourceReader,
        unique_cursors: dict,
    ) -> GenerationResult:
        """
        This function is used to generate data for a single process, includes steps:
        1. Build sub-tasks in GenIterStatement
        2. Load data source (if any)
        3. Modify/Generate data by executing sub-tasks

        :param source_reader: chunk-scoped reader handing this page its source window
            (ordered: paged load; random/cumulated/unique: window of the cached pool).
        :return: Dictionary with generated products.
        """
        root_context: SetupContext = context.root

        # Determine number of data to be processed
        processed_data_count = page_end - page_start
        pagination = DataSourcePagination(skip=page_start, limit=processed_data_count)

        # Extract converter list for post-processing
        converter_list = create_converter_list(context, stmt.converter)

        # 1: Build sub-tasks in GenIterStatement
        tasks = [create_task(child_stmt, root_context, pagination) for child_stmt in stmt.sub_statements]

        # 2: Load this page's window of the data source (file, database, memory, ...)
        source_data, build_from_source = source_reader.read_page(page_start, page_end)

        # Used below to lazily evaluate scripted source templates after sub-tasks ran
        source_scripted = root_context.source_scripted(stmt.source_script)

        # Store temp result
        product_holder = GenerationResult()
        result = []

        # Parsed once per page when in time-series mode; None otherwise.
        ts_config = stmt.get_time_series_config()

        # 3: Modify/Generate data by executing sub-tasks
        for idx in range(processed_data_count):
            # A source that has ended builds no record. This check stays before GenIterContext: a context draws a
            # child seed from the run's root stream, so an unused one would shift every later random draw (#689).
            if build_from_source and idx >= len(source_data):
                break
            # Create sub-context for each product record creation
            ctx = GenIterContext(context, stmt.name, unique_cursors=unique_cursors)
            # Get current worker_id from outermost gen_stmt
            ctx.worker_id = worker_id

            # Time-series mode: expose `ts` namespace (now/step/series) in the script context.
            # Use the global index (page_start + idx) so series/step are stable across chunks.
            if ts_config is not None:
                ctx.current_variables["ts"] = ts_config.at(page_start + idx)

            # Set current product to the product from data source if building from datasource
            budget = root_context.total_row_budget
            if isinstance(budget, TotalRowBudget):
                budget.reserve()
            if build_from_source:
                row = copy.deepcopy(source_data[idx])
                if stmt.columns is None:
                    ctx.current_product = row
                else:
                    # Unlisted columns stay readable as row variables but are not emitted (#447).
                    ctx.current_product = {name: row[name] for name in stmt.columns if name in row}
                    ctx.current_variables.update({name: row[name] for name in row if name not in ctx.current_product})

            # Child rows join the page only with their parent row: a source that ends later in this row drops both.
            row_products: dict[str, list] = {}
            try:
                # Start executing sub-tasks
                for task in tasks:
                    # Collect product from sub-generate task and add into product_holder
                    if not isinstance(task, GenSubTask | CommonSubTask):
                        raise TypeError(f"Unsupported generation task type: {type(task).__name__}")
                    if isinstance(task.statement, GenerateStatement | ConditionStatement):
                        # Execute sub generate task
                        sub_gen_result = task.execute(ctx)
                        if isinstance(sub_gen_result, dict):
                            for key, value in sub_gen_result.items():
                                row_products[key] = row_products.get(key, []) + value
                                # Store temp product in context for later evaluate
                                inner_generate_key = key.split("|", 1)[-1].strip()
                                ctx.current_variables[inner_generate_key] = value
                    else:
                        task.execute(ctx)
                # Post-process product by applying converters
                for converter in converter_list:
                    converted_product = converter.convert(ctx.current_product)
                    if not isinstance(converted_product, dict):
                        raise ValueError(
                            f"Product converter must return a dictionary, but got {type(converted_product)}"
                        )
                    ctx.current_product = converted_product

                # Lazily evaluate source script after executing sub-tasks
                if source_scripted:
                    # Evaluate python expression in source
                    prefix = stmt.variable_prefix or root_context.default_variable_prefix
                    suffix = stmt.variable_suffix or root_context.default_variable_suffix
                    evaluated_product = evaluate_source_template(ctx, ctx.current_product, prefix, suffix)
                    # Update current product with evaluated product
                    if not isinstance(evaluated_product, dict):
                        raise ValueError(
                            f"Source script evaluated result must be a dictionary, but got {type(evaluated_product)}"
                        )
                    ctx.current_product = evaluated_product

                result.append(ctx.current_product)
                for key, value in row_products.items():
                    product_holder[key] = product_holder.get(key, []) + value
                product_holder.nested_exports.extend(ctx.pending_exports)
            except StopIteration:
                if isinstance(budget, TotalRowBudget):
                    budget.release(1 + sum(len(rows) for rows in row_products.values()))
                # Stop generating data if one of datasource reach the end
                reached_end = (
                    f"Data generator sub-task {task.__class__.__name__} '{task.statement.name}' has already reached "
                    f"the end"
                )
                if build_from_source or isinstance(context, GenIterContext):
                    logger.info(reached_end)
                else:
                    # The count asked for more rows: a run that writes fewer must not look complete. A nested
                    # generate ends once for each parent row, so only the outermost one warns.
                    logger.warning(
                        f"{reached_end}; '{stmt.name}' wrote {len(result)} of {processed_data_count} rows of this page"
                    )
                break

        # 4. Return product for later export
        product_holder[stmt.full_name] = result

        def record_nested(export: NestedExport) -> None:
            product_holder.record_export(export.export, worker_id)
            for child in export.children:
                record_nested(child)

        for export in product_holder.nested_exports:
            record_nested(export)
        return product_holder

    @staticmethod
    def mp_preprocess(worker_id: int):
        """
        Preprocess function for multiprocessing worker. Deserialize namespace functions and generators.
        """
        loglevel = os.getenv("LOG_LEVEL", "INFO")
        setup_logger(logger_name="DATAMIMIC", worker_name=f"WORK-{worker_id}", level=loglevel)
