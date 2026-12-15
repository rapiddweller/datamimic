# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from __future__ import annotations  # Enable forward declarations

import copy
import posixpath
import random
import secrets
from abc import ABC, abstractmethod
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from random import Random
from typing import Literal, TypeAlias

from faker import Faker

from datamimic_ce.domains.api import (
    BaseLiteralGenerator,
    Converter,
    CustomConverter,
    IdentifierRegistry,
    RunSeed,
    derive_child_seed,
    spawn_rng,
)
from datamimic_ce.engine.dsl.api import (
    ConnectionProfileLoader,
    GenerateStatement,
    SetupStatement,
    TemplateStatement,
    resolve_variable_delimiters,
)
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceDeclaration
from datamimic_ce.engine.io.api import (
    ClientConfig,
    ExportSession,
    ExportSettings,
    SourceBindings,
    SourceScope,
    TestResultExporter,
    new_export_settings,
    open_exports,
    open_sources,
)
from datamimic_ce.engine.runtime.contexts.demographic_context import DemographicContext
from datamimic_ce.engine.runtime.contexts.products import GenerationPlan, TotalRowBudget
from datamimic_ce.engine.runtime.contracts import BoundedGeneration, BoundedGenerations, StatementTransformer
from datamimic_ce.engine.runtime.logging import logger

# isort: split
import datamimic_ce.engine.runtime.scripting.evaluation as evaluation
from datamimic_ce.engine.runtime.scripting.expression_globals import expression_globals, rebind_seeded_script_names
from datamimic_ce.engine.runtime.scripting.plugins import execute_script
from datamimic_ce.engine.runtime.storage.global_increment import GlobalIncrementRegistry
from datamimic_ce.engine.runtime.storage.memstore_manager import MemstoreManager
from datamimic_ce.randomness import RandomSource


@dataclass(frozen=True)
class WorkerContextPayload:
    task_id: str
    context: bytes
    namespace_functions: bytes
    generators: bytes
    source_bindings: SourceBindings


SourceLengthKey: TypeAlias = tuple[str | None, str | None, SourceDeclaration | None]


class Context(ABC):
    def __init__(self, root_context: SetupContext):  # noqa: F821
        self._root = root_context

    @property
    def root(self) -> SetupContext:  # noqa: F821
        return self._root

    @property
    @abstractmethod
    def rng(self) -> RandomSource:
        """The rng for randomness driven by this context (Random or random module)."""

    @abstractmethod
    def enter_generator(self, element: str) -> None:
        """Give this copy of the context the stream of the generator built for ``element``."""

    def evaluate_python_expression(
        self,
        expr: str,
        local_namespace: dict[str, object] | None = None,
        *,
        diagnostic_expression: str | None = None,
        text_from_data: bool = False,
        bind_class: Callable[[type], object] | None = None,
    ) -> object:
        """
        Get reference from current variables and attributes
        :param local_namespace:
        :param expr:
        :return:
        """
        current_context = self
        # Init data_dict with local_namespace
        data_dict = {} if local_namespace is None else copy.deepcopy(local_namespace)

        # Update data_dict with root context's properties'
        if current_context.root.properties is not None:
            data_dict.update(current_context.root.properties)

        # Update data_dict with current context's variables and products
        content_tree = self.get_content_variables_products(current_context)
        data_dict.update(content_tree)

        evaluation.dotable_namespace(
            data_dict,
            expr,
            text_from_data=text_from_data,
            script_names=current_context.root.namespace,
            bind_class=bind_class,
        )

        # Canonical scope aliases, mirroring DATAMIMIC EE (bound only when not already a user name):
        #  - `this`: the current content scope, so `this.field` == bare `field` (essential in nested
        #    scopes where a bare sibling name is wrapped under the scope name and does not resolve).
        #  - `parent`: the immediate parent generate/nestedKey scope.
        #  - `root`: the full merged content tree from the outermost scope down (root.<field> / root.<name>.<field>).
        if evaluation.THIS_SCOPE not in data_dict:
            data_dict[evaluation.THIS_SCOPE] = evaluation.DotableDict(self._current_scope())
        if evaluation.PARENT_SCOPE not in data_dict:
            parent_scope = self._parent_scope()
            if parent_scope:
                data_dict[evaluation.PARENT_SCOPE] = evaluation.DotableDict(parent_scope)
        if evaluation.ROOT_SCOPE not in data_dict:
            data_dict[evaluation.ROOT_SCOPE] = evaluation.DotableDict(dict(content_tree))

        is_seeded = self.root.is_seeded
        eval_globals = expression_globals(
            is_seeded=is_seeded,
            rng=self.rng if is_seeded else None,
            seeded_faker_supplier=lambda: self.root.seeded_faker,
        )
        return evaluation.evaluate_python(
            expr, eval_globals, data_dict, diagnostic_expression=diagnostic_expression, text_from_data=text_from_data
        )

    def _current_scope(self) -> dict[str, object]:
        """The current content scope for the ``this`` alias: ``this.field`` resolves to the same value as
        bare ``field``. In a generate/iterate that is the record's variables + products (products win on a
        name clash); at setup level it is the setup namespace + global variables."""
        if self is self.root:
            return {**self.root.namespace, **self.root.global_variables}
        return self.scope_content()

    def _parent_scope(self) -> dict[str, object]:
        """The immediate parent scope for the ``parent`` alias: the parent generate/nestedKey's
        variables + products. Empty when there is no enclosing generate scope (top-level = setup parent)."""
        if self is self.root:
            return {}
        parent = self.parent
        if parent is not None and parent is not parent.root:
            return parent.scope_content()
        return {}

    @property
    def parent(self) -> Context | None:
        return None

    @property
    def scope_name(self) -> str:
        return ""

    def scope_content(self) -> dict[str, object]:
        return {}

    @staticmethod
    def get_content_variables_products(current_context: Context) -> dict[str, object]:
        data_dict: dict[str, object] = {}
        # SetupContext evaluate script
        if current_context is current_context.root:
            # Add current variable & product of outermost context
            data_dict = {
                **current_context.root.namespace,
                **current_context.root.global_variables,
                **data_dict,
            }
        # GenIterContext evaluate script
        else:
            # Nested wrapping tree: each scope holds its child scope under the child's name, so a
            # qualified path like `orders.line_items.product.field` resolves; the outermost scope's
            # own vars land at the top level and the setup namespace/globals merge in.
            self_context = current_context
            self_is_outermost = False
            while current_context is not current_context.root:
                parent_context = current_context.parent
                scope_content = current_context.scope_content()
                if parent_context is None or parent_context is parent_context.root:
                    data_dict = {
                        **current_context.root.namespace,
                        **current_context.root.global_variables,
                        **scope_content,
                        **data_dict,
                    }
                    self_is_outermost = current_context is self_context
                    break
                data_dict = {current_context.scope_name: {**scope_content, **data_dict}}
                current_context = parent_context
            # The scope evaluating THIS script also resolves its own variables/products by bare
            # name, not only nested under its own scope name (mirrors what `this.` already exposes -
            # a sibling <variable> feeding a <key> script in the same nested scope). Self fills in
            # names an ancestor doesn't already provide bare; an ancestor's own bare name always
            # wins on a clash (`**data_dict` last), so a script combining an ancestor's and its own
            # same-named variable (e.g. `id + simple_user.id`, a real fixture in this repo) keeps
            # resolving bare `id` to the ancestor's, exactly as before this change.
            if not self_is_outermost and self_context is not self_context.root:
                data_dict = {**self_context.scope_content(), **data_dict}

        return data_dict


class SetupContext(Context):
    """Root execution context with an IO-owned source scope and cached source lengths."""

    def __init__(
        self,
        memstore_manager: MemstoreManager,
        task_id: str,
        test_mode: bool,
        test_result_exporter: TestResultExporter,
        default_separator: str,
        default_locale: str,
        default_dataset: str,
        use_mp: bool | None,
        descriptor_dir: Path,
        num_process: int | None,
        default_variable_prefix: str,
        default_variable_suffix: str,
        default_line_separator: str | None,
        *,
        data_source_len: dict[SourceLengthKey, int] | None = None,
        properties: dict[str, str] | dict[str, object] | None = None,
        namespace: dict[str, object] | None = None,
        global_variables: dict[str, object] | None = None,
        generators: dict | None = None,
        default_source_scripted: bool | None = None,
        report_logging: bool = True,
        demographic_context: DemographicContext | None = None,
        run_seed: RunSeed | None = None,
        domain_identifier_registry: IdentifierRegistry | None = None,
        runtime_environment: Literal["development", "production"] = "production",
        included_statement_transformer: StatementTransformer | None = None,
        profile_loader: ConnectionProfileLoader | None = None,
        total_row_limit: int | None = None,
        bounded_generations: BoundedGenerations | None = None,
        step_key: str | None = None,
        generator_key: str | None = None,
        sources: SourceScope | None = None,
    ) -> None:
        # SetupContext is always its root_context
        super().__init__(self)
        self._descriptor_dir = descriptor_dir
        self.sources = sources if sources is not None else open_sources(task_id, memstore_manager.find_memstore, {})
        self._pending_client_configs: dict[str, ClientConfig] = {}
        self._data_source_len: dict[SourceLengthKey, int] = {} if data_source_len is None else data_source_len
        # Per-statement distribution seed, computed once and reused across a statement's pages so
        # paginated sub-task selection (random / cumulated / unique) stays globally consistent.
        self._distribution_seed_cache: dict[str | None, int] = {}
        self._properties: dict[str, str] | dict[str, object] = {} if properties is None else properties
        self._memstore_manager = memstore_manager
        self._namespace: dict[str, object] = {} if namespace is None else namespace
        self._max_count = 1000
        self._default_separator = default_separator or ","
        self._default_locale: str = default_locale or "en_US"
        self._default_dataset = default_dataset
        self._default_line_separator = default_line_separator or "\n"
        self._default_encoding = "utf-8"
        self._use_mp = use_mp  # IMPORTANT: do not set default bool value to use_mp for config propagation
        self._task_id = task_id
        self._test_mode = test_mode
        self._test_result_exporter = test_result_exporter
        self._generators = generators or {}
        self._global_variables: dict[str, object] = {} if global_variables is None else global_variables
        self._num_process = num_process
        self._global_increment_registry: GlobalIncrementRegistry | None = None
        self._domain_identifier_registry = (
            IdentifierRegistry() if domain_identifier_registry is None else domain_identifier_registry
        )
        self._default_variable_prefix = default_variable_prefix
        self._default_variable_suffix = default_variable_suffix
        # IMPORTANT: do not set default bool value to default_source_scripted for config propagation
        self._default_source_scripted = default_source_scripted
        self._report_logging = report_logging
        self._export_session: ExportSession | None = None
        # True for the copy an <include> inside a <generate> runs its steps in; such steps run once per row.
        self._within_generate = False
        self._demographic_context = demographic_context
        self._run_seed = run_seed if run_seed is not None else RunSeed.create(None)
        self.runtime_environment = runtime_environment
        self.included_statement_transformer = included_statement_transformer
        self.profile_loader = profile_loader
        self.generation_plan: GenerationPlan | None = None
        self._bounded_generations = bounded_generations
        self._total_row_budget = TotalRowBudget(total_row_limit) if total_row_limit is not None else None
        # How often this context ran each included step, so that a repeated include gets its own stream.
        self._step_runs: dict[str, int] = {}
        self._enter_stream(step_key, generator_key)
        self._seeded_faker: Faker | None = None

    def _enter_stream(self, step_key: str | None, generator_key: str | None = None) -> None:
        """Start the generator stream root: variables/keys without their own seed fork a reproducible child RNG
        from it. The entry keeps ``Random(rngSeed)``; an included step keys its stream from the seed and its
        step key, so two steps differ and a replay agrees (#463). A generator that takes the context keys its
        stream from the step key and its own element, so two generators do not repeat each other (#473)."""
        self._step_key = step_key
        self._generator_key = generator_key
        seed: int | None
        if generator_key is not None:
            seed = self._run_seed.int_for(f"generator|{step_key or ''}|{generator_key}")
        elif step_key is None:
            seed = self._run_seed.value
        else:
            seed = self._run_seed.int_for(f"include|{step_key}")
        self._root_rng: Random | None = Random(seed) if self._run_seed.seeded else None
        # Cached call-time rng â€” populated lazily on first ``.rng`` access.
        self._call_rng: RandomSource | None = None

    @property
    def global_increment_registry(self) -> GlobalIncrementRegistry | None:
        return self._global_increment_registry

    def global_increments(self) -> GlobalIncrementRegistry:
        """The run's global counters, created on first use. A step shares the registry of the run that includes it."""
        if self._global_increment_registry is None:
            self._global_increment_registry = GlobalIncrementRegistry()
        return self._global_increment_registry

    def enter_step(
        self,
        uri: str,
        parent: SetupContext,
        counters: GlobalIncrementRegistry,
        *,
        within_generate: bool = False,
    ) -> None:
        """Make this copy of ``parent`` the context of the included step ``uri``. The step key is the parent's
        key, the step path (relative to the project root in CE) and how often ``parent`` ran it before; it
        does not change when other steps move or the project moves to another directory."""
        path = posixpath.normpath(uri)
        run = parent._step_runs.get(path, 0)
        parent._step_runs[path] = run + 1
        self._enter_stream(f"{parent._step_key or ''}/{path}#{run}")
        self._global_increment_registry = counters
        self._within_generate = self._within_generate or within_generate

    def enter_generator(self, element: str) -> None:
        """Give this copy of the context the stream of the generator built for ``element``."""
        self._enter_stream(self._step_key, element)

    def derive_seeded_rng(self) -> Random | None:
        """Fork a reproducible child RNG from the model-wide root seed.

        Returns ``None`` when no ``<setup rngSeed>`` was given, so the caller stays
        unseeded (wall-clock random).
        """
        return spawn_rng(self._root_rng) if self._root_rng is not None else None

    @property
    def run_seed(self) -> RunSeed:
        return self._run_seed

    @property
    def is_seeded(self) -> bool:
        """True when a model-wide <setup rngSeed> was given (determinism is expected)."""
        return self._run_seed.seeded

    @property
    def rng(self) -> RandomSource:
        """Cached call-time rng. Mirrors ``GenIterContext.rng`` so ``ctx.rng``
        works whether ``ctx`` is a SetupContext or a GenIterContext."""
        if self._call_rng is None:
            derived = self.derive_seeded_rng()
            self._call_rng = derived if derived is not None else random
        return self._call_rng

    @property
    def seeded_faker(self) -> Faker:
        """The Faker behind ``fake`` in this run's seeded script expressions; one per run keeps runs
        sharing a Python process from reseeding each other's instance."""
        if self._seeded_faker is None:
            self._seeded_faker = Faker()
        return self._seeded_faker

    def __deepcopy__(self, memo: dict[int, object]) -> SetupContext:
        copied = self._copy_context(memo, worker=False)
        memo[id(self)] = copied
        return copied

    def _copy_context(self, memo: dict[int, object], *, worker: bool) -> SetupContext:
        copied = SetupContext(
            task_id=self._task_id,
            memstore_manager=self._memstore_manager,
            use_mp=copy.deepcopy(self._use_mp, memo),
            sources=copy.deepcopy(self.sources, memo),
            data_source_len=copy.deepcopy(self._data_source_len, memo),
            properties=copy.deepcopy(self._properties, memo),
            namespace=self._deepcopy_namespace(memo),
            test_mode=self._test_mode,
            descriptor_dir=self._descriptor_dir,
            test_result_exporter=TestResultExporter() if worker else self._test_result_exporter,
            default_separator=self._default_separator,
            default_dataset=self._default_dataset,
            default_locale=self._default_locale,
            global_variables=self._global_variables.copy() if worker else self._global_variables,
            generators=None if worker else copy.deepcopy(self._generators, memo),
            num_process=copy.deepcopy(self._num_process, memo),
            default_variable_prefix=self._default_variable_prefix,
            default_variable_suffix=self._default_variable_suffix,
            default_line_separator=copy.deepcopy(self._default_line_separator, memo),
            default_source_scripted=self._default_source_scripted,
            report_logging=copy.deepcopy(self._report_logging),
            demographic_context=copy.deepcopy(self._demographic_context, memo),
            run_seed=self._run_seed,
            domain_identifier_registry=copy.deepcopy(self._domain_identifier_registry, memo),
            runtime_environment=self.runtime_environment,
            included_statement_transformer=self.included_statement_transformer,
            profile_loader=self.profile_loader,
            bounded_generations=self._bounded_generations,
            step_key=self._step_key,
            generator_key=self._generator_key,
        )
        copied._inherit_run(self, memo)
        return copied

    def _inherit_run(self, parent: SetupContext, memo: dict[int, object]) -> None:
        self._pending_client_configs = copy.deepcopy(parent._pending_client_configs, memo)
        self._within_generate = parent._within_generate
        self.generation_plan = parent.generation_plan
        self._total_row_budget = parent._total_row_budget

    def bounded_generation(self, statement: GenerateStatement) -> BoundedGeneration | None:
        """Includes share the current run's evidence. Equal product names can denote different declarations."""
        return None if self._bounded_generations is None else self._bounded_generations[statement]

    @property
    def total_row_budget(self) -> TotalRowBudget | None:
        return self._total_row_budget

    @property
    def domain_identifier_registry(self) -> IdentifierRegistry:
        return self._domain_identifier_registry

    def _deepcopy_namespace(self, memo: dict[int, object]) -> dict[str, object]:
        """
        Deepcopy namespace attribute, excluding non-pickleable objects.
        :param memo:
        :return:
        """
        if id(self._namespace) in memo:
            return copy.deepcopy(self._namespace, memo)
        copied_namespace: dict[str, object] = {}
        for key, value in self._namespace.items():
            try:
                copied_namespace[key] = copy.deepcopy(value, memo)
            except TypeError as e:
                if self._use_mp:
                    logger.error(
                        "You are using multiprocessing, this means global imports are not supported "
                        "in your python script, please remove global imports and try again or alternatively "
                        "switch back to single process mode."
                    )
                    raise Exception("Global imports are not supported in multiprocessing mode.") from e
                logger.debug(f"Cannot deepcopy namespace item '{key}': {e}. Use the original object")
                copied_namespace[key] = value  # Use the original object if deepcopy fails
        return copied_namespace

    def eval_namespace(self, content: str) -> dict[str, object]:
        """
        Evaluate a given code content in a controlled namespace and update the dynamic classes.

        :param content: str, Python code to be executed.
        :return: dict, updated fields in the namespace.
        """
        # Prepare the namespace outside the lock
        initial_ns = dict(self._namespace)

        # Add Generator and Converter to the namespace for evaluation
        ns = {
            "Generator": BaseLiteralGenerator,
            "Converter": Converter,
            "CustomConverter": CustomConverter,
        }
        initial_ns.update(ns)

        execute_script(content, initial_ns)
        # Under a seed, imported random/datetime/... must be the seeded stand-ins, or one script makes the whole
        # run unseeded (#357). They stay private to the script: expressions keep their own seeded globals.
        private = (
            rebind_seeded_script_names(initial_ns, self.rng, lambda: self.root.seeded_faker)
            if self.root.is_seeded
            else frozenset()
        )

        # Identify updated fields and remove functions from the namespace
        updated_fields: dict[str, object] = {}
        for key, value in initial_ns.items():
            if (
                key not in private
                and not key.startswith("__")
                and not key.endswith("__")
                and (key not in self._namespace or self._namespace[key] != initial_ns[key])
            ):
                updated_fields[key] = value

        # Logging for debugging
        logger.debug(f"Updated namespace with fields: {updated_fields.keys()}")

        return updated_fields

    def get_dynamic_class(self, class_name: str) -> object | None:
        """
        Get dynamic class from namespace by class name is mostly for the usecase of
        dynamic generator and converter creation.
        :param class_name: for example: "CustomIntegerGenerator"
        :return: class object from namespace
        """
        return self._namespace.get(class_name)

    def update_with_stmt(self, stmt: SetupStatement) -> None:
        """
        Update new created setup_context with its own setup_stmt (propagate parent context props to sub context)
        :param stmt:
        :return:
        """
        if stmt.use_mp is not None:
            self.use_mp = stmt.use_mp
        if stmt.default_separator is not None:
            self.default_separator = stmt.default_separator
        if stmt.default_locale is not None:
            self.default_locale = stmt.default_locale
        if stmt.default_dataset is not None:
            self.default_dataset = stmt.default_dataset
        if stmt.num_process is not None:
            self.num_process = stmt.num_process
        if stmt.default_line_separator is not None:
            self._default_line_separator = stmt.default_line_separator
        if stmt.default_source_scripted is not None:
            self._default_source_scripted = stmt.default_source_scripted
        if stmt.report_logging is not None:
            self.report_logging = stmt.report_logging
        self.default_variable_prefix, self.default_variable_suffix = self.variable_delimiters(stmt)

    @property
    def demographic_context(self) -> DemographicContext | None:
        return self._demographic_context

    def set_demographic_context(self, context: DemographicContext) -> None:
        # Keep demographics explicit on the root context instead of mutable module globals.
        self._demographic_context = context

    def source_access(self) -> SourceScope:
        return self.sources

    @property
    def data_source_len(self) -> dict[SourceLengthKey, int]:
        return self._data_source_len

    @property
    def properties(self) -> dict[str, str] | dict[str, object]:
        return self._properties

    @properties.setter
    def properties(self, value: dict[str, str] | dict[str, object]) -> None:
        self._properties = value

    @property
    def memstore_manager(self) -> MemstoreManager:
        return self._memstore_manager

    @property
    def namespace(self) -> dict[str, object]:
        return self._namespace

    @namespace.setter
    def namespace(self, value: dict[str, object]) -> None:
        self._namespace = value

    @property
    def use_mp(self) -> bool | None:
        return self._use_mp

    @use_mp.setter
    def use_mp(self, value: bool | None) -> None:
        self._use_mp = value

    @property
    def task_id(self) -> str:
        return self._task_id

    @property
    def test_mode(self) -> bool:
        return self._test_mode

    @property
    def test_result_exporter(self) -> TestResultExporter:
        return self._test_result_exporter

    @property
    def descriptor_dir(self) -> Path:
        return self._descriptor_dir

    def new_export_settings(self) -> ExportSettings:
        return new_export_settings(
            self.descriptor_dir,
            self.default_encoding,
            self.default_separator,
            self.default_line_separator,
            bool(self.use_mp),
        )

    def open_export_session(self, worker_id: int | None) -> ExportSession:
        settings = self.generation_plan.export_settings if self.generation_plan else None
        return open_exports(
            worker_id,
            self.sources,
            settings or self.new_export_settings(),
            self.memstore_manager,
            self.test_result_exporter,
            capture_after_merge=self.test_mode,
        )

    def shared_export_session(self, worker_id: int | None) -> ExportSession:
        if self._export_session is None:
            self._export_session = self.open_export_session(worker_id)
        return self._export_session

    def generation_scope(self, *, outermost: bool = False) -> ExitStack:
        # A generator-based context manager rewrites __traceback__ on frozen domain errors.
        scope = ExitStack()
        scope.callback(self._restore_generation, self.generation_plan, outermost)
        return scope

    def _restore_generation(self, previous: GenerationPlan | None, outermost: bool) -> None:
        self.generation_plan = previous
        if outermost:
            self._export_session = None

    def plan_generation(self, count: int, workers: int, settings: ExportSettings | None) -> None:
        self.generation_plan = GenerationPlan(count, workers, export_settings=settings)

    def plan_nested_key(self, count: int) -> None:
        outer = self.generation_plan
        self.generation_plan = GenerationPlan(
            count,
            outer.workers if outer else 1,
            nested_key=True,
            export_settings=outer.export_settings if outer else None,
        )

    @property
    def within_generate(self) -> bool:
        return self._within_generate

    @property
    def default_separator(self) -> str:
        return self._default_separator

    @default_separator.setter
    def default_separator(self, value: str) -> None:
        self._default_separator = value

    @property
    def default_locale(self) -> str:
        return self._default_locale

    @default_locale.setter
    def default_locale(self, value: str) -> None:
        self._default_locale = value

    @property
    def default_dataset(self) -> str:
        return self._default_dataset

    @default_dataset.setter
    def default_dataset(self, value: str) -> None:
        self._default_dataset = value

    @property
    def global_variables(self) -> dict[str, object]:
        return self._global_variables

    @property
    def generators(self) -> dict:
        return self._generators

    @property
    def num_process(self) -> int | None:
        return self._num_process

    @num_process.setter
    def num_process(self, value: int | None) -> None:
        self._num_process = value

    def variable_delimiters(self, statement: TemplateStatement) -> tuple[str, str]:
        """Resolve against the active include scope at the point of use."""
        return resolve_variable_delimiters(statement, self.default_variable_prefix, self.default_variable_suffix)

    @property
    def default_variable_prefix(self) -> str:
        return self._default_variable_prefix

    @default_variable_prefix.setter
    def default_variable_prefix(self, value: str) -> None:
        self._default_variable_prefix = value

    @property
    def default_variable_suffix(self) -> str:
        return self._default_variable_suffix

    @default_variable_suffix.setter
    def default_variable_suffix(self, value: str) -> None:
        self._default_variable_suffix = value

    @property
    def default_line_separator(self) -> str:
        return self._default_line_separator

    @property
    def default_source_scripted(self) -> bool | None:
        return self._default_source_scripted

    def source_scripted(self, explicit: bool | None) -> bool:
        """A statement's own sourceScripted wins; without one the setup default applies."""
        return explicit if explicit is not None else bool(self._default_source_scripted)

    @property
    def report_logging(self) -> bool:
        return self._report_logging

    @report_logging.setter
    def report_logging(self, value: bool) -> None:
        self._report_logging = value

    @property
    def default_encoding(self) -> str:
        return self._default_encoding

    def register_client_config(self, client_id: str, config: ClientConfig) -> None:
        self._pending_client_configs[client_id] = config

    def bind_pending_clients(self) -> None:
        if self._pending_client_configs:
            self._namespace.update(self.sources.bind(self._pending_client_configs))
            self._pending_client_configs.clear()

    def worker_projection(self) -> tuple[SetupContext, dict[str, object]]:
        functions: dict[str, object] = {}
        namespace: dict[str, object] = {}
        for key, value in self._namespace.items():
            if callable(value):
                functions[key] = value
            else:
                namespace[key] = value

        # Keep the original value graph for the pickle hook, which resolves both current
        # and retired descriptors by sender identity.
        memo: dict[int, object] = {
            id(self.sources): self.sources,
            id(self._properties): self._properties.copy(),
            id(self._namespace): namespace,
        }
        return self._copy_context(memo, worker=True), functions

    def restore_worker_graphs(self, functions: dict[str, object], generators: dict) -> None:
        self._namespace.update(functions)
        # Keep the unpickler's mapping: generator objects can refer back to it.
        self._generators = generators

    def stable_distribution_seed(self, key: str | None) -> int:
        """A distribution seed that stays constant across a statement's pages and workers (``key`` is the
        statement full_name, unique per statement). A sub-task is rebuilt per page, so a fresh seed per call
        would break paginated random / cumulated / unique selection. Seeded runs draw it once from the root
        stream and cache it; unseeded runs key it from the run seed."""
        if not self._run_seed.seeded:
            return self._run_seed.int_for(f"distribution|{key}")
        if key not in self._distribution_seed_cache:
            self._distribution_seed_cache[key] = self.get_distribution_seed()
        return self._distribution_seed_cache[key]

    def get_distribution_seed(self) -> int:
        """A fresh seed for source shuffling (``distribution="random"``): drawn from the root stream when
        seeded, so a seeded read replays; random otherwise (the privacy-maximized default)."""
        if self._root_rng is None:
            return secrets.randbits(63)
        return derive_child_seed(self._root_rng)
