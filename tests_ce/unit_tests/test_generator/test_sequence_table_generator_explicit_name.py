# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""SequenceTableGenerator explicit sequence= name (migration parity: DBSequenceGenerator binds to
an arbitrarily DBA-named native sequence, e.g. 'zsv.t_angebote_id_seq' - not derivable from the
{type}_{name}_seq convention). Unit-tested with a recording fake client (same precedent as
test_generator_cache_behavior.py) because the assertion target is the literal string that reaches
the client, which a live-DB DSL test can't observe directly."""

import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from datamimic_ce.engine.dsl.api import Dbms, GenerateStatement
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceDeclaration
from datamimic_ce.engine.io.api import open_sources
from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient
from datamimic_ce.engine.io.exporters.diagnostics.test_result_exporter import TestResultExporter
from datamimic_ce.engine.runtime.contexts.context import SetupContext
from datamimic_ce.engine.runtime.storage.memstore_manager import MemstoreManager
from datamimic_ce.engine.runtime.tasks.values.construction.factory import GeneratorUtil
from datamimic_ce.errors import ErrorCode, GeneratorConfigError


class DummyRootGenStmt(GenerateStatement):
    def __init__(self, type_: str = "orders", count: str | None = "10", num_process: int | None = None):
        self._source_declaration = SourceDeclaration(None, type_, None, None, None, None, 0, None, None)
        self._count = count
        self._num_process = num_process


class DummyStmt:
    def __init__(self, name: str, database: str, root_gen):
        self.name = name
        self.parent_stmt = root_gen
        self.database = database


class RecordingRdbmsClient(RdbmsClient):
    """Records every sequence_name it is asked for, so tests can assert the literal string."""

    def __init__(self):
        self._seq = {}
        self.requested_names: list[str] = []
        self._credential = SimpleNamespace(dbms=Dbms.POSTGRESQL)

    def reserve_sequence_block(
        self, sequence_name: str, count: int, table_name: str | None = None, column_name: str | None = None
    ) -> int:
        self.requested_names.append(sequence_name)
        start = self._seq.get(sequence_name, 1000)
        self._seq[sequence_name] = start + count
        return start


@pytest.fixture()
def setup_context() -> SetupContext:
    return SetupContext(
        memstore_manager=MemstoreManager(),
        task_id=str(uuid.uuid4()),
        test_mode=True,
        test_result_exporter=TestResultExporter(),
        default_separator=",",
        default_locale="en_US",
        default_dataset="default",
        use_mp=False,
        descriptor_dir=Path("."),
        num_process=1,
        default_variable_prefix="${",
        default_variable_suffix="}",
        default_line_separator="\n",
        data_source_len={},
        properties={},
        namespace={},
        global_variables={},
        generators={},
        default_source_scripted=False,
        report_logging=False,
    )


def _make(
    setup_context: SetupContext,
    generator_str: str,
    key: str,
    count: str | None = "5",
    database: str | None = "db1",
):
    client = RecordingRdbmsClient()
    setup_context.sources = open_sources(
        setup_context.task_id, setup_context.memstore_manager.find_memstore, {"db1": client}
    )
    root_gen = DummyRootGenStmt(type_="orders", count=count)
    stmt = DummyStmt(name="id", database=database, root_gen=root_gen)
    gen = GeneratorUtil(context=setup_context).create_generator(generator_str, stmt=stmt, key=key)
    return gen, client


def test_default_name_is_the_existing_convention(setup_context: SetupContext):
    gen, client = _make(setup_context, "SequenceTableGenerator", key="k1")
    gen.generate()
    assert client.requested_names == ["orders_id_seq"]


def test_empty_parens_behave_like_no_parens(setup_context: SetupContext):
    gen, client = _make(setup_context, "SequenceTableGenerator()", key="k2")
    gen.generate()
    assert client.requested_names == ["orders_id_seq"]


@pytest.mark.parametrize(
    "expression",
    [
        "SequenceTableGenerator(sequence='zsv.t_angebote_id_seq')",
        " SequenceTableGenerator (sequence='zsv.t_angebote_id_seq') ",
    ],
)
def test_explicit_sequence_name_reaches_client_verbatim(setup_context: SetupContext, expression: str):
    gen, client = _make(setup_context, expression, key="k3")
    assert client.requested_names == []
    gen.pre_execute(setup_context)
    assert client.requested_names == ["zsv.t_angebote_id_seq"]


def test_pre_execute_uses_convention_name_when_no_override(setup_context: SetupContext):
    gen, client = _make(setup_context, "SequenceTableGenerator", key="k4")
    gen.pre_execute(setup_context)
    assert client.requested_names == ["orders_id_seq"]


def test_positional_arg_is_rejected(setup_context: SetupContext):
    with pytest.raises(GeneratorConfigError, match="positional") as caught:
        _make(setup_context, "SequenceTableGenerator('positional_value')", key="k5")
    assert caught.value.code is ErrorCode.GENERATOR_CONFIG
    assert caught.value.issue_code is None
    assert "use sequence='...'" in str(caught.value)


def test_unsupported_kwarg_is_rejected(setup_context: SetupContext):
    with pytest.raises(GeneratorConfigError, match="only the 'sequence' keyword argument") as caught:
        _make(setup_context, "SequenceTableGenerator(bogus='x')", key="k6")
    assert caught.value.code is ErrorCode.GENERATOR_CONFIG
    assert caught.value.issue_code is None
    assert "bogus" not in str(caught.value)


def test_malformed_args_are_rejected(setup_context: SetupContext):
    with pytest.raises(GeneratorConfigError, match="valid syntax") as caught:
        _make(setup_context, "SequenceTableGenerator(sequence=)", key="k7")
    assert caught.value.code is ErrorCode.GENERATOR_CONFIG
    assert caught.value.issue_code is None
    assert type(caught.value.__cause__) is SyntaxError


@pytest.mark.parametrize(
    ("expression", "reason"),
    [
        ("SequenceTableGenerator(sequence='first', sequence='second')", "only once"),
        ("SequenceTableGenerator(); other()", "valid syntax"),
    ],
)
def test_ambiguous_sequence_invocation_is_rejected(setup_context: SetupContext, expression: str, reason: str):
    with pytest.raises(GeneratorConfigError, match=reason) as caught:
        _make(setup_context, expression, key="invalid")
    assert caught.value.code is ErrorCode.GENERATOR_CONFIG
    assert "second" not in str(caught.value)


def test_non_string_sequence_is_rejected(setup_context: SetupContext):
    with pytest.raises(GeneratorConfigError, match="sequence must be a string literal") as caught:
        _make(setup_context, "SequenceTableGenerator(sequence=42)", key="k8")
    assert caught.value.code is ErrorCode.GENERATOR_CONFIG
    assert caught.value.issue_code is None


def test_missing_generate_count_has_useful_error(setup_context: SetupContext):
    with pytest.raises(
        GeneratorConfigError,
        match="SequenceTableGenerator requires a generate count",
    ) as caught:
        _make(setup_context, "SequenceTableGenerator", key="k9", count=None)
    assert caught.value.code is ErrorCode.GENERATOR_CONFIG
    assert caught.value.issue_code is None


def test_missing_database_name_has_useful_error(setup_context: SetupContext):
    with pytest.raises(GeneratorConfigError, match="requires a configured database client") as caught:
        _make(setup_context, "SequenceTableGenerator", key="k10", database=None)
    assert caught.value.code is ErrorCode.GENERATOR_CONFIG
    assert caught.value.issue_code is None


def test_unknown_sequence_kwarg_retains_only_allowed_parameter_repair(setup_context: SetupContext):
    sentinel = "AUDIT_SEQUENCE_PRIVATE_KEY_8e2a"
    with pytest.raises(GeneratorConfigError) as caught:
        _make(setup_context, f"SequenceTableGenerator({sentinel}='{sentinel}')", key="private-kwarg")
    error = caught.value
    assert error.code is ErrorCode.GENERATOR_CONFIG
    assert error.issue_code is None
    assert "only the 'sequence' keyword argument" in str(error)
    assert error.constructor_reason is not None
    assert sentinel not in str(error)


def test_malformed_sequence_syntax_keeps_native_cause_private(setup_context: SetupContext):
    sentinel = "AUDIT_SEQUENCE_PRIVATE_SYNTAX_1d4f"
    with pytest.raises(GeneratorConfigError) as caught:
        _make(setup_context, f"SequenceTableGenerator(sequence='{sentinel}') trailing", key="private-syntax")
    error = caught.value
    assert error.code is ErrorCode.GENERATOR_CONFIG
    assert error.issue_code is None
    assert "valid syntax" in str(error)
    assert type(error.__cause__) is SyntaxError
    assert sentinel in error.__cause__.text
    assert sentinel not in str(error)
