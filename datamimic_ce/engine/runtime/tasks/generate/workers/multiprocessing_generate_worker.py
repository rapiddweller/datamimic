# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com
import multiprocessing
from contextlib import ExitStack, suppress

from datamimic_ce.engine.dsl.api import GenerateStatement
from datamimic_ce.engine.runtime.contexts.context import WorkerContextPayload
from datamimic_ce.engine.runtime.contexts.products import GenerationResult
from datamimic_ce.engine.runtime.tasks.generate.workers.generate_worker import GenerateWorker
from datamimic_ce.errors.context.descriptor_identity import descriptor_scope, get_descriptor_stack


class MultiprocessingGenerateWorker(GenerateWorker):
    """
    Worker class for generating and exporting data by page in multiprocessing using multiprocessing.
    """

    def mp_process(
        self,
        copied_context: WorkerContextPayload,
        statement: GenerateStatement,
        chunks: list[tuple[int, int]],
        page_size: int,
    ) -> dict[str, list]:
        """
        Multiprocessing process for generating, exporting data by page, and merging result.
        """
        # A spawned worker starts without the descriptor scopes: carry them, so that an error in an included step
        # names that step, as it does in a single-process run.
        descriptors = get_descriptor_stack()
        # Execute generate task using multiprocessing
        with multiprocessing.get_context("spawn").Pool(processes=len(chunks)) as pool:
            mp_result = pool.map(
                self.mp_wrapper,
                [
                    (
                        copied_context,
                        statement,
                        worker_id,
                        chunk_start,
                        chunk_end,
                        page_size,
                        descriptors,
                    )
                    for worker_id, (chunk_start, chunk_end) in enumerate(chunks, 1)
                ],
            )

        # Merge result from all workers by product name
        merged_result = GenerationResult()
        for result in mp_result:
            merged_result.merge_exports(result)
            merged_result.merge_memstore_rows(result)
            merged_result.produced_rows += result.produced_rows
            for product_name, product_data_list in result.items():
                merged_result[product_name] = merged_result.get(product_name, []) + product_data_list

        return merged_result

    @staticmethod
    def mp_wrapper(args):
        """
        Wrapper function for multiprocessing.
        """
        # Unpack arguments
        payload, stmt, worker_id, chunk_start, chunk_end, page_size, descriptors = args
        with ExitStack() as scopes:
            # The entry first, then each including step: the same stack the parent ran the statement in.
            for descriptor in descriptors:
                scopes.enter_context(descriptor_scope(descriptor))
            return MultiprocessingGenerateWorker._run_chunk(payload, stmt, worker_id, chunk_start, chunk_end, page_size)

    @staticmethod
    def _run_chunk(payload, stmt, worker_id, chunk_start, chunk_end, page_size):
        from datamimic_ce.engine.runtime.tasks.generate.workers.generate_worker import GenerateWorker

        context = None
        try:
            context = GenerateWorker.deserialize_worker_context(payload)

            from datamimic_ce.engine.runtime.process_titles import set_generate_worker_process_title

            set_generate_worker_process_title(
                worker_id=worker_id,
                task_id=context.root.task_id,
                statement=stmt.full_name,
                chunk=(chunk_start, chunk_end),
            )

            GenerateWorker.mp_preprocess(worker_id)

            result = GenerateWorker.generate_and_export_data_by_chunk(
                context, stmt, worker_id, chunk_start, chunk_end, page_size
            )
        except BaseException:
            if context is not None:
                with suppress(BaseException):
                    GenerateWorker.cleanup_worker_context(context)
            raise
        else:
            if context is not None:
                GenerateWorker.cleanup_worker_context(context)
            return result
