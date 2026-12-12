# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

import math

from datamimic_ce.engine.dsl.api import (
    ATTR_COUNT,
    ATTR_WHERE,
    EL_GENERATE,
    CompositeStatement,
    GenerateStatement,
    KeyStatement,
    Statement,
    iter_generate_statements,
)
from datamimic_ce.engine.dsl.targets import resolve_memstore_entity
from datamimic_ce.engine.io.api import (
    cleanup_exporter_chunks,
    complete_exports,
    deliver_products,
    describe_targets,
)
from datamimic_ce.engine.runtime.contexts.context import Context, SetupContext
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.contexts.products import (
    GenerationPlan,
    GenerationResult,
    TotalRowBudget,
)
from datamimic_ce.engine.runtime.logging import gen_timer, logger
from datamimic_ce.engine.runtime.tasks.base.counts import get_int_count, resolve_count
from datamimic_ce.engine.runtime.tasks.base.dispatch import create_task
from datamimic_ce.engine.runtime.tasks.base.task import CommonSubTask
from datamimic_ce.engine.runtime.tasks.generate.policies.single_process_policy import resolve_single_process
from datamimic_ce.engine.runtime.tasks.generate.workers.generate_worker import GenerateWorker
from datamimic_ce.engine.runtime.tasks.sources.length import (
    data_source_cache_key,
    needs_selector_source_count,
    set_data_source_length,
)
from datamimic_ce.errors import DescriptorLocation, IssueCode, operation_error, task_config_error


class GenerateTask(CommonSubTask):
    """
    Task class for generating data based on the GenerateStatement.

    """

    statement_type = GenerateStatement

    def __init__(self, statement: GenerateStatement):
        self._statement = statement

    @property
    def statement(self) -> GenerateStatement:
        return self._statement

    @staticmethod
    def is_outermost(context: SetupContext | GenIterContext) -> bool:
        return isinstance(context, SetupContext) and not context.within_generate

    def _determine_count(self, context: SetupContext | GenIterContext) -> int:
        """
        Determine the count of records to generate.

        :param context: Context instance.
        :return: Number of records to generate.
        """
        root_context: SetupContext = context.root

        # Scan statements to check data source length (and cyclic)
        # Only scan on outermost gen_stmt
        self._scan_data_source(context, self._statement)

        # Time-series mode: total rows = count_series * ticks_per_series.
        # `count` is optional here and defaults to 1 series.
        ts_config = self._statement.get_time_series_config()
        if ts_config is not None:
            series_count = get_int_count(self._statement.count, context, element_tag=EL_GENERATE)
            series_count = 1 if series_count is None else series_count
            return self._bounded(root_context, series_count * ts_config.ticks_per_series) or 0

        # Get count from statement: explicit count, or a random value within the
        # minCount/maxCount range (seed-bound via context.rng). Same resolution as <nestedKey>.
        count = resolve_count(
            get_int_count(self._statement.count, context, element_tag=EL_GENERATE),
            self._statement.min_count,
            self._statement.max_count,
            context.rng,
        )

        # Set length of data source if count is not defined explicitly in statement
        kept_rows = False
        if count is None:
            # Check if "selector" is defined with "source"
            if self.statement.selector:
                count = root_context.data_source_len.get(data_source_cache_key(self.statement))
                if count is None:
                    raise task_config_error(code=IssueCode.TASK_COUNT_SELECTOR_UNSUPPORTED_CLIENT)
            else:
                count = root_context.data_source_len[data_source_cache_key(self.statement)]
                kept_rows = self.statement.where is not None

        # Check if there is a special consumer (e.g., mongodb_upsert)
        if count == 0 and describe_targets(root_context.sources, self.statement.targets).has_mongodb_upsert:
            # Upsert one collection when no record found by query
            count = 1

        count = self._bounded(root_context, count, kept_rows=kept_rows)
        if count is None:
            raise ValueError("resolved generate count is missing")

        self._warn_count_above_source(context, count)

        return count

    def _bounded(self, root: SetupContext, count: int | None, *, kept_rows: bool = False) -> int | None:
        """Refuse a runtime count above the bounded Authoring limit instead of truncating it. A count of the rows
        that where= kept is a row count, not a descriptor value, so the error carries it for Build. An accepted count
        is added to the run evidence: a source or generator that ends early stops the rows without an error, so Build
        compares its capture with this total."""
        capture = root.bounded_generation(self._statement)
        if count is None or capture is None:
            return count
        limit = capture.limit
        if count > limit:
            error = task_config_error(
                code=IssueCode.TASK_COUNT_ABOVE_BOUNDED_LIMIT,
                count=count,
                limit=limit,
                location=DescriptorLocation(EL_GENERATE, attribute=ATTR_WHERE if kept_rows else ATTR_COUNT),
            )
            if kept_rows:
                error.kept_rows = count
            raise error
        capture.resolved_rows += count
        return count

    def _warn_count_above_source(self, context: SetupContext | GenIterContext, count: int) -> None:
        """An explicit digit count above the source length caps SILENTLY at the source
        size when cyclic is off — warn so the underrun is visible before anyone counts
        output rows. Top-level statements only (executed once => warned once); cumulated
        samples with replacement and never runs out."""
        stmt = self._statement
        if (
            not GenerateTask.is_outermost(context)
            or stmt.source is None
            or not (isinstance(stmt.count, str) and stmt.count.isdigit())
            or stmt.cyclic
            or stmt.distribution.samples_with_replacement
            or stmt.weight_column is not None
        ):
            return
        ds_len = context.root.data_source_len.get(data_source_cache_key(stmt))
        if ds_len is not None and count > ds_len:
            logger.warning(
                f"<generate> '{stmt.name}': count={count} exceeds the {ds_len} rows "
                f"{'available' if stmt.where is None else 'kept by where='} from "
                f"source '{stmt.source}' and cyclic is off — only {ds_len} rows will be generated. "
                f'Set cyclic="True" to wrap the source, or drop count=.'
            )

    def _calculate_default_page_size(self, entity_count: int) -> int:
        """
        Calculate default page size for processing by page.

        :param entity_count: Total number of entities.
        :return: Page size.
        """
        stmt_page_size = self.statement.page_size
        # Return page size if defined in statement explicitly
        if stmt_page_size is not None:
            logger.debug(f"Using page size {stmt_page_size:,} defined in statement")
            if stmt_page_size < 100:
                logger.warning(f"Using low page size {stmt_page_size} (< 100) may cause performance issues")
            return max(1, stmt_page_size)

        if entity_count == 0:
            return 1

        default_page_size = 10000 if entity_count > 10000 else entity_count

        # Reduce default page size if column count > 25
        col_count = len(self.statement.sub_statements)
        if col_count > 25:
            reduction_factor = col_count / 25
            default_page_size = int(default_page_size / reduction_factor)

        # Log calculated default page size
        default_page_size = max(1, default_page_size)
        logger.debug(f"Using default page size {default_page_size} for processing by page")

        return default_page_size

    @staticmethod
    def _scan_data_source(ctx: SetupContext | GenIterContext, statement: Statement) -> None:
        """
        Scan data source and set data source length.

        :param ctx: SetupContext instance.
        :param statement: Statement instance.
        :return: None
        """
        # 1. Scan statement
        set_data_source_length(ctx, statement)
        # 2. Scan sub-statement
        if isinstance(statement, CompositeStatement):
            for child_stmt in statement.sub_statements:
                # A nested query can depend on the enclosing row, which does not exist during this scan.
                # Its own GenerateTask scans it later, with that row available.
                if isinstance(child_stmt, GenerateStatement) and child_stmt.selector:
                    if needs_selector_source_count(child_stmt):
                        continue
                    prefix = child_stmt.variable_prefix or ctx.root.default_variable_prefix
                    if prefix in child_stmt.selector:
                        continue
                GenerateTask._scan_data_source(ctx, child_stmt)

    @staticmethod
    def _determine_num_workers(context: GenIterContext | SetupContext, stmt: GenerateStatement) -> int:
        """Number of worker processes. 1 for inner gen_stmt; otherwise the requested count unless a
        single-process policy (unique/composite/delete — see single_process_policy) overrides it."""
        # Do not apply multiprocessing for inner gen_stmt
        if not GenerateTask.is_outermost(context):
            return 1

        # Get number of workers from statement, setup context, or default to 1
        current_setup_context = context.root

        if (
            isinstance(current_setup_context.total_row_budget, TotalRowBudget)
            or current_setup_context.bounded_generation(stmt) is not None
        ):
            return 1

        if stmt.num_process is not None:
            num_workers = stmt.num_process
        elif current_setup_context.num_process is not None:
            num_workers = current_setup_context.num_process
        else:
            num_workers = 1

        forced = resolve_single_process(
            stmt,
            num_workers,
            current_setup_context.is_seeded,
            current_setup_context.sources,
            generators=current_setup_context.generators,
        )
        return forced if forced is not None else num_workers

    def _execute_statement_operation(self, context: SetupContext | GenIterContext) -> dict[str, list]:
        """Run a source-free ``clear`` or ``drop`` exactly once, before any count, source or worker exists.

        The statement carries no rows: the product is registered empty, as for count 0, and the exporter performs
        the operation on the target entity."""
        stmt = self._statement
        self._assert_statement_operation_shape(context)
        # No product: nothing is captured for test mode and no memstore consumes it (other targets are refused).
        return GenerateWorker.run_statement_operation(stmt, context.root)

    def _assert_statement_operation_shape(self, context: SetupContext | GenIterContext) -> None:
        """Fail closed with I928 before any database access when a clear or drop is not source-free, one-time and
        root-level, as in EE (BC-4.0-016)."""
        stmt = self._statement
        problem = stmt.operation_intent_problem(nested=not self.is_outermost(context))
        if problem is None:
            facts = describe_targets(context.root.sources, stmt.targets)
            for client, _ in stmt.client_operations:
                if client not in facts.configured_clients:
                    problem = (
                        f"target client '{client}' is not configured",
                        f"define a database client with id '{client}' before using this target",
                    )
                    break
        if problem is not None:
            reason, migration = problem
            raise operation_error(
                code=IssueCode.OPERATION_INTENT_INVALID,
                target=stmt.operation_target,
                reason=reason,
                migration=migration,
            )

    def _assert_delete_selects_rows(self, context: SetupContext | GenIterContext) -> None:
        """Fail closed with I928 before any database access when a ``delete`` would remove everything its database
        source reads: that is a ``clear`` or ``drop`` written as a delete (BC-4.0-016)."""
        stmt = self._statement
        if not stmt.delete_target:
            return
        facts = describe_targets(context.root.sources, stmt.targets, stmt.source)
        problem = stmt.delete_intent_problem(source_is_database=facts.source_is_database)
        if problem is not None:
            reason, migration = problem
            raise operation_error(
                code=IssueCode.OPERATION_INTENT_INVALID,
                target=stmt.delete_target,
                reason=reason,
                migration=migration,
            )

    def _assert_create_table_shape(self, context: SetupContext | GenIterContext) -> None:
        """Fail closed with I984 before any database access when createTable cannot define its table once."""
        stmt = self._statement
        if stmt.create_table is None:
            return
        capture = context.root.bounded_generation(stmt)
        if capture is not None and capture.table_clients:
            return  # Build checked the rules before it removed the database targets
        configured = describe_targets(context.root.sources, stmt.targets).configured_clients
        rdbms_clients = tuple(
            (client, dbms) for client in sorted(stmt.target_client_ids) if (dbms := configured.get(client)) is not None
        )
        problem = stmt.create_table_problem(nested=not self.is_outermost(context), rdbms_clients=rdbms_clients)
        if problem is not None:
            reason, migration = problem
            raise operation_error(
                code=IssueCode.OPERATION_CREATE_TABLE_INVALID, target=stmt.name, reason=reason, migration=migration
            )

    def execute(
        self,
        context: SetupContext | GenIterContext,
    ) -> dict[str, list] | None:
        """
        Execute generate task.
        First, generate data and export data by page.
        Second:
        - If gen_stmt is inner, return generated product to outermost gen_stmt.
        - Otherwise, export gathered product with lazy exporter on outermost gen_stmt.

        :param context: Context instance.
        :return: Generated product data or None.
        """
        if self.statement.is_statement_operation:
            return self._execute_statement_operation(context)
        self._assert_delete_selects_rows(context)
        self._assert_create_table_shape(context)
        outermost = self.is_outermost(context)
        previous_plan = context.root.generation_plan
        primary_error: BaseException | None = None
        with gen_timer("process", context.root.report_logging, self.statement.full_name, not outermost) as timer_result:
            try:
                # Determine count of generate process
                count = self._determine_count(context)
                timer_result["records_count"] = count

                # Resolve the actual execution plan before pre-executing generators. Stateful
                # generators must reserve ranges for the worker count the scheduler will really use.
                num_workers = self._determine_num_workers(context, self.statement)
                context.root.generation_plan = GenerationPlan(count, num_workers)

                # Pre-execute sub-tasks before generating any data
                self.pre_execute(context)

                # Count 0: no worker runs, no page is exported — but the product must still
                # be registered (empty) with the lazy exporters, otherwise its key silently
                # vanishes from test capture and memstore reads. No data crosses processes.
                # (export_memstore tolerates missing nested keys itself.)
                if count == 0:
                    empty_result: dict[str, list] = {self.statement.full_name: []}
                    if isinstance(context, SetupContext):
                        deliver_products(
                            context.open_export_session(None),
                            empty_result if context.test_mode else None,
                            self._store_deliveries(empty_result),
                        )
                    return empty_result

                # Calculate page size for processing by page
                page_size = self._calculate_default_page_size(count)

                # Execute generate task by page in multiprocessing
                if outermost and isinstance(context, SetupContext) and num_workers > 1:
                    self._reject_positional_sequences_under_mp()
                    # Serialize context for the worker processes
                    copied_context = GenerateWorker.serialize_worker_context(context)

                    # Determine chunk data indices based on chunk size and required data count
                    # then populate to workers, such as (0, 1000), (1000, 2000), etc.
                    chunk_size = math.ceil(count / num_workers)
                    chunks = [(i * chunk_size, min((i + 1) * chunk_size, count)) for i in range(num_workers)]
                    logger.info(f"Generating data by page in {num_workers} workers with chunks {chunks}")

                    # Determine multiprocessing platform and process data in parallel
                    mp_platform = self._statement.mp_platform or "multiprocessing"
                    if mp_platform != "multiprocessing":
                        raise task_config_error(
                            code=IssueCode.TASK_MP_PLATFORM_UNSUPPORTED,
                            mp_platform=mp_platform,
                            stmt_name=self.statement.full_name,
                        )
                    from datamimic_ce.engine.runtime.tasks.generate.workers.multiprocessing_generate_worker import (
                        MultiprocessingGenerateWorker,
                    )

                    merged_result = MultiprocessingGenerateWorker().mp_process(
                        copied_context, self._statement, chunks, page_size
                    )

                # Execute generate task by page in single process
                else:
                    if isinstance(context, SetupContext) and context.export_session is None:
                        context.export_session = context.open_export_session(None)
                    # If inner gen_stmt, pass worker_id from outermost gen_stmt to inner gen_stmt
                    worker_id = context.worker_id if isinstance(context, GenIterContext) else 1
                    merged_result = GenerateWorker.generate_and_export_data_by_chunk(
                        context, self._statement, worker_id, 0, count, page_size
                    )

                # Update the actual record count in the timer result
                if isinstance(merged_result, GenerationResult):
                    actual_count = merged_result.produced_rows
                    if actual_count != count:
                        logger.info(
                            f"Requested to generate {count:,} records but actually "
                            f"generated {actual_count:,} records due to filtering"
                        )
                    timer_result["records_count"] = actual_count

                # At the end of OUTERMOST gen_stmt:
                # - export gathered product with LAZY exporters, such as TestResultExporter, MemstoreExporter,...
                # - gather and upload ARTIFACT exporters, such as TXT, JSON,... then clean temp directory
                if isinstance(context, SetupContext):
                    scope = context.export_session or context.open_export_session(None)
                    deliver_products(
                        scope,
                        merged_result if context.test_mode else None,
                        self._store_deliveries(merged_result),
                    )
                    if isinstance(merged_result, GenerationResult):
                        complete_exports(scope, merged_result.exports)

                return merged_result

            except BaseException as error:
                primary_error = error
                raise
            finally:
                context.root.generation_plan = previous_plan
                # Clean temp directory on outermost gen_stmt
                if outermost:
                    context.root.export_session = None
                    try:
                        cleanup_exporter_chunks(context.root.descriptor_dir, context.root.task_id)
                    except OSError as cleanup_error:
                        if primary_error is None:
                            raise
                        primary_error.add_note(f"Exporter cleanup also failed: {type(cleanup_error).__name__}")

    def _store_deliveries(self, result: dict[str, list]):
        by_slot = result.memstore_rows if isinstance(result, GenerationResult) else {}
        for slot, producer in enumerate(iter_generate_statements(self.statement)):
            yield (
                resolve_memstore_entity(producer.target_entity, producer.name),
                producer.targets,
                by_slot.get(slot, []),
            )

    def _reject_positional_sequences_under_mp(self) -> None:
        """A positional number sequence (step/shuffle/wedge/...) is a stateful iterator that
        restarts in every worker process - two workers would emit the SAME values, silently
        duplicating what the sequence guarantees to be unique. Fail loudly instead; drop
        numProcess/multiprocessing (or the sequence) to proceed."""
        from datamimic_ce.engine.dsl.api import CompositeStatement, KeyStatement
        from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import is_positional_number_sequence

        # The ENTIRE subtree runs inside the workers, so scan it fully - a sequence key nested
        # in an inner <generate>/<nestedKey> duplicates just the same as a top-level one.
        stack: list = list(self.statement.sub_statements)
        while stack:
            sub_stmt = stack.pop()
            if isinstance(sub_stmt, CompositeStatement):
                stack.extend(sub_stmt.sub_statements)
            if isinstance(sub_stmt, KeyStatement) and is_positional_number_sequence(sub_stmt.distribution):
                raise ValueError(
                    f"<generate> '{self.statement.full_name}': distribution=\"{sub_stmt.distribution}\" on "
                    f"key '{sub_stmt.name}' is a positional sequence and cannot run with multiprocessing - "
                    f"each worker would restart it and emit duplicate values. Run single-process "
                    f"(drop numProcess/multiprocessing) or use a per-row distribution."
                )

    def pre_execute(self, context: Context):
        """
        Pre-execute task in single process before multiprocessing execution.

        :param context: Context instance.
        :return: None
        """
        root_context = context.root

        pre_tasks = [
            create_task(child_stmt, root_context, None)
            for child_stmt in self.statement.sub_statements
            if isinstance(child_stmt, KeyStatement)
        ]
        for task in pre_tasks:
            task.pre_execute(context)
