# test_generate_task.py

from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, call, patch

import pytest

from datamimic_ce.engine.dsl.api import DescriptorParser, GenerateStatement, TimeSeriesConfig
from datamimic_ce.engine.dsl.statements.setup.setup_statement import SetupStatement
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceDeclaration
from datamimic_ce.engine.io.api import load_connection_profile, open_sources
from datamimic_ce.engine.io.clients.mongodb_client import MongoDBClient
from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient
from datamimic_ce.engine.io.exporters.database.mongodb_exporter import MongoDBExporter
from datamimic_ce.engine.runtime.contexts.context import SetupContext
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.contexts.records import dict_nested_update
from datamimic_ce.engine.runtime.contracts import BoundedGeneration
from datamimic_ce.engine.runtime.storage.memstore_manager import MemstoreManager
from datamimic_ce.engine.runtime.tasks.generate.task import GenerateTask
from datamimic_ce.engine.runtime.tasks.setup.setup_task import SetupTask
from datamimic_ce.errors import TaskConfigError


class TestGenerateTask:
    @pytest.fixture
    def mock_gen_iter_context(self) -> GenIterContext:
        """Setup a comprehensive mock of GenIterContext with all required attributes and methods."""
        # Create the mock for GenIterContext
        gen_iter_context = MagicMock(spec=GenIterContext)

        # Set up attributes with realistic values
        gen_iter_context._current_name = "test_name"
        gen_iter_context._current_product = {"field1": "value1"}
        gen_iter_context._current_variables = {"var1": "value1"}
        gen_iter_context._namespace = {"CustomClass": MagicMock()}

        # Mock the parent context
        gen_iter_context._parent = MagicMock(spec=SetupContext)
        type(gen_iter_context).parent = PropertyMock(return_value=gen_iter_context._parent)

        # Property methods
        type(gen_iter_context).current_name = PropertyMock(return_value=gen_iter_context._current_name)
        type(gen_iter_context).current_product = PropertyMock(
            return_value=gen_iter_context._current_product,
            fset=lambda self, value: setattr(self, "_current_product", value),
        )
        type(gen_iter_context).current_variables = PropertyMock(return_value=gen_iter_context._current_variables)

        # Mock methods
        gen_iter_context.get_namespace.return_value = gen_iter_context._namespace

        def mock_add_current_product_field(key_path, value):
            """Mock method to update current product using a key path."""
            dict_nested_update(gen_iter_context._current_product, key_path, value)

        gen_iter_context.add_current_product_field.side_effect = mock_add_current_product_field

        return gen_iter_context

    @pytest.fixture
    def mock_context(self) -> SetupContext:
        """Setup a comprehensive mock of SetupContext with all required attributes and methods."""
        # Create the context mock
        context = MagicMock(spec=SetupContext)
        context.root = context  # For nested context access
        context.generation_plan = None
        context.bounded_generation.return_value = None

        # Set attributes with realistic values
        context.use_mp = True
        context.within_generate = False
        context.test_mode = False
        context.report_logging = True
        context.num_process = 4
        context.task_id = "test_task_id"
        context.descriptor_dir = Path("/path/to/descriptors")
        context.data_source_len = {"test_full_name": 1000}
        context.default_variable_prefix = "{{"
        context.default_variable_suffix = "}}"
        context.default_separator = ","
        context.default_locale = "en_US"
        context.default_dataset = "default"
        context.default_source_scripted = False
        context.default_line_separator = "\n"
        context.default_encoding = "utf-8"
        context.global_variables = {"var1": "value1"}
        context.generators = {"gen1": MagicMock()}
        context.properties = {"prop1": "value1"}
        context.namespace = {"CustomClass": MagicMock()}
        context.current_seed = 42

        # Setup memstore manager
        context.memstore_manager = MagicMock(spec=MemstoreManager)
        context.memstore_manager.contain.return_value = False

        # Setup clients
        mock_mongo_client = MagicMock(spec=MongoDBClient)
        context.sources = open_sources(context.task_id, lambda _name: None, {"mongodb": mock_mongo_client})

        # Mock for evaluating namespace
        def mock_eval_namespace(content):
            updated_fields = {"dynamic_var": "new_value"}
            context.namespace.update(updated_fields)
            return updated_fields

        context.eval_namespace.side_effect = mock_eval_namespace

        return context

    @pytest.fixture
    def mock_statement(self):
        """Setup statement mock with all required attributes and methods."""
        statement = MagicMock(spec=GenerateStatement)

        # Set basic attributes
        statement.full_name = "test_full_name"
        statement.name = "test_name"
        statement.sub_statements = []
        statement.targets = {"mongodb.upsert", "file.write"}
        statement.is_statement_operation = False
        statement.target_client_ids = frozenset()
        statement.script = None
        statement.source_declaration = SourceDeclaration(None, None, None, None, None, None, 0, None, None)
        statement.blank_selector_attribute = None
        statement.columns = None
        statement.source_type = None
        statement.source_entity = None
        statement.weight_column = None
        statement.source = None
        statement.multiprocessing = True
        statement.page_size = 10000
        statement.cyclic = True
        statement.offset = 0
        statement.bucket = "test_bucket"
        statement.container = "test_container"
        statement.variable_prefix = "test_prefix"
        statement.variable_suffix = "test_suffix"
        statement.distribution = "uniform"
        statement.converter = "json"
        statement.min_count = None
        statement.max_count = None
        statement.declared_count = 1000
        statement._source_uri = "mongodb://localhost:27017"
        statement._separator = ","
        statement._storage_id = "custom-storage-id"
        statement.export_declaration.create_table = False
        statement.start = None
        statement.end = None
        statement.interval = None
        statement.get_time_series_config.return_value = None

        return statement

    @pytest.fixture
    def generate_task(self, mock_statement):
        """Create GenerateTask instance with mocked dependencies."""
        return GenerateTask(mock_statement)

    def test_determine_count_default(self, generate_task, mock_context):
        """Test _determine_count when no count is specified."""
        mock_context.data_source_len = {generate_task.statement.full_name: 1000}
        count = generate_task._determine_count(mock_context)
        assert count == 1000

    def test_determine_count_with_explicit_count(self, generate_task, mock_context, mock_statement):
        """Test _determine_count with an explicitly set count."""
        mock_statement.declared_count = 500
        count = generate_task._determine_count(mock_context)
        assert count == 500

    def test_file_limit_tracks_each_scan_and_only_counts_accepted_rows(
        self, generate_task, mock_context, mock_statement
    ):
        capture = BoundedGeneration(limit=3, use_limit=True)
        mock_context.bounded_generation.return_value = capture
        mock_statement.declared_count = None
        mock_statement.file_format = "csv"
        with patch.object(generate_task, "_scan_data_source", side_effect=[2, 4, 4]):
            assert generate_task._determine_count(mock_context) == 2
            assert (capture.file_rows, capture.resolved_rows) == (2, 2)
            assert generate_task._determine_count(mock_context) == 3
            assert (capture.file_rows, capture.resolved_rows) == (4, 5)
            capture.use_limit = False
            with pytest.raises(TaskConfigError):
                generate_task._determine_count(mock_context)
            assert capture.resolved_rows == 5

    def test_time_series_expansion_is_bounded_before_planning(self, generate_task, mock_context, mock_statement):
        mock_statement.declared_count = 2
        mock_context.bounded_generation.return_value = BoundedGeneration(limit=5)
        mock_statement.get_time_series_config.return_value = TimeSeriesConfig.parse("2026-01-01", "2026-01-04", "P1D")

        with patch.object(generate_task, "pre_execute") as pre_execute:
            with pytest.raises(TaskConfigError) as caught:
                generate_task.execute(mock_context)
            pre_execute.assert_not_called()

        assert caught.value.issue_code.value == "I800"

    @pytest.mark.parametrize(("count", "rows"), [(None, 3), ("0", 0), ("1", 3)])
    def test_time_series_count(self, generate_task, mock_context, mock_statement, count, rows):
        mock_statement.declared_count = 1 if count is None else int(count)
        mock_context.bounded_generation.return_value = BoundedGeneration(limit=5)
        mock_statement.get_time_series_config.return_value = TimeSeriesConfig.parse("2026-01-01", "2026-01-04", "P1D")

        assert generate_task._determine_count(mock_context) == rows

    def test_determine_count_with_selector(self, mock_context):
        """Selector interpolation uses the setup defaults before the IO count."""
        from datamimic_ce.engine.dsl.model.generation.generate_model import GenerateModel

        stmt = GenerateStatement(
            GenerateModel(name="rows", source="test_source", selector="select <<source_name>>"), None
        )
        stmt.sub_statements = []
        mock_context.default_variable_prefix = "<<"
        mock_context.default_variable_suffix = ">>"
        mock_context.evaluate_python_expression.return_value = "source_rows"
        mock_client = MagicMock(spec=RdbmsClient)
        mock_client.count_query_length.return_value = 750
        mock_context.sources = open_sources(mock_context.task_id, lambda _name: None, {"test_source": mock_client})

        assert GenerateTask(stmt)._determine_count(mock_context) == 750
        mock_client.count_query_length.assert_called_once_with("select source_rows")

    def test_determine_count_with_selector_invalid_client(self, mock_context):
        from datamimic_ce.engine.dsl.model.generation.generate_model import GenerateModel

        stmt = GenerateStatement(GenerateModel(name="rows", source="test_source", selector="select 1"), None)
        stmt.sub_statements = []
        mock_context.sources = open_sources(mock_context.task_id, lambda _name: None, {})
        with pytest.raises(TaskConfigError, match=".*only supports DatabaseClient.*") as caught:
            GenerateTask(stmt)._determine_count(mock_context)
        assert caught.value.issue_code.value == "I808"

    @pytest.mark.parametrize("platform", ["unknown", "ray"])
    def test_execute_unsupported_platform_keeps_portable_identity(
        self, generate_task, mock_context, mock_statement, platform
    ):
        mock_statement.mp_platform = platform
        with (
            patch.object(generate_task, "_determine_count", return_value=2),
            patch.object(generate_task, "_determine_num_workers", return_value=2),
            patch.object(generate_task, "pre_execute"),
            patch.object(generate_task, "_reject_positional_sequences_under_mp"),
            patch(
                "datamimic_ce.engine.runtime.tasks.generate.task.GenerateWorker.serialize_worker_context",
                return_value={},
            ),
            patch("datamimic_ce.engine.runtime.tasks.generate.task.cleanup_exporter_chunks"),
            pytest.raises(TaskConfigError) as caught,
        ):
            generate_task.execute(mock_context)
        assert caught.value.issue_code.value == "I848"
        assert platform in str(caught.value)

    def test_calculate_default_page_size(self, generate_task, mock_statement):
        """Test _calculate_default_page_size calculation."""
        # Test with entity count > 10000
        size = generate_task._calculate_default_page_size(15000)
        assert size == 10000

        # Test with statement page_size set
        mock_statement.page_size = 500
        size = generate_task._calculate_default_page_size(15000)
        assert size == 500

    @pytest.mark.parametrize(
        "entity_count, expected_size",
        [
            (0, 1),
            (50, 50),
            (500, 500),
            (5000, 5000),
            (15000, 10000),  # Max default page size is 10,000
        ],
    )
    def test_calculate_default_page_size_various_counts(
        self, generate_task, mock_statement, entity_count, expected_size
    ):
        """Test _calculate_default_page_size with various entity counts."""
        mock_statement.page_size = None
        size = generate_task._calculate_default_page_size(entity_count)
        assert size == expected_size

    def test_calculate_default_page_size_with_statement_page_size(self, generate_task, mock_statement):
        """Test page size when the statement's page_size is set."""
        mock_statement.page_size = 100
        size = generate_task._calculate_default_page_size(1000)
        assert size == 100
        assert mock_statement.page_size == 100

    @pytest.mark.skip("Need rework with ray")
    def test_execute_single_process(self, generate_task, mock_context, mock_statement):
        """Test single-process execution flow."""
        with (
            patch.object(generate_task, "_sp_generate") as mock_sp_generate,
            patch.object(generate_task, "_calculate_default_page_size") as mock_calc_page_size,
        ):
            mock_sp_generate.return_value = {"test_full_name": []}
            mock_calc_page_size.return_value = 100

            # Execute with multiprocessing disabled
            mock_context.use_mp = False
            mock_context.num_process = 1  # Add this line
            mock_statement.multiprocessing = False  # Ensure multiprocessing is disabled
            mock_statement.declared_count = 1000

            generate_task.execute(mock_context)

            mock_sp_generate.assert_called()
            mock_calc_page_size.assert_called()

    @pytest.mark.skip("Need rework with ray")
    def test_execute_multiprocess(self, generate_task, mock_context, mock_statement):
        """Test multiprocess execution flow."""
        with (
            patch.object(generate_task, "_mp_page_process") as mock_mp_process,
            patch.object(generate_task, "_calculate_default_page_size") as mock_calc_page_size,
        ):
            # Enable multiprocessing
            mock_statement.multiprocessing = True
            mock_context.use_mp = True
            mock_statement.declared_count = 1000
            mock_calc_page_size.return_value = 100

            generate_task.execute(mock_context)

            mock_mp_process.assert_called_once()
            mock_calc_page_size.assert_called_once()

    @pytest.mark.parametrize(
        ("attributes", "scan_now"),
        [
            ({"selector": "select 1", "count": "1"}, True),
            ({"selector": "select 1"}, False),
            ({"selector": "select <<parent.id>>", "count": "1"}, False),
        ],
    )
    def test_nested_selector_scan_timing(self, mock_context, attributes, scan_now):
        from datamimic_ce.engine.dsl.model.generation.generate_model import GenerateModel

        parent = GenerateStatement(GenerateModel(name="parent", count="1"), None)
        child = GenerateStatement(GenerateModel(name="rows", source="db", **attributes), parent)
        parent.sub_statements = [child]
        child.sub_statements = []
        mock_context.default_variable_prefix = "<<"
        with patch("datamimic_ce.engine.runtime.tasks.generate.task.set_data_source_length") as measure:
            GenerateTask._scan_data_source(mock_context, parent)
        expected = [call(mock_context, parent)]
        if scan_now:
            expected.append(call(mock_context, child))
        assert measure.call_args_list == expected

    def test_scan_data_source(self, generate_task, mock_context):
        """Test _scan_data_source method."""
        with patch(
            "datamimic_ce.engine.runtime.tasks.generate.task.set_data_source_length"
        ) as mock_set_data_source_length:
            GenerateTask._scan_data_source(mock_context, generate_task.statement)

            mock_set_data_source_length.assert_called_once_with(mock_context, generate_task.statement)

    @staticmethod
    def _get_chunk_indices(chunk_size: int, data_count: int) -> list:
        """
        Create list of chunk indices based on chunk size and required data count.

        :param chunk_size: Size of each chunk.
        :param data_count: Total data count.
        :return: List of tuples representing chunk indices.
        """
        return [(i, min(i + chunk_size, data_count)) for i in range(0, data_count, chunk_size)]

    def test_get_chunk_indices(self, generate_task):
        """Test _get_chunk_indices calculation."""
        indices = TestGenerateTask._get_chunk_indices(100, 250)
        expected = [(0, 100), (100, 200), (200, 250)]
        assert indices == expected

    def test_pre_execute_only_reserves_direct_keys_in_order(self, mock_context):
        xml = (
            '<setup><generate name="orders" count="2"><id name="id" constant="1"/>'
            '<nestedKey name="item"><key name="code" constant="nested"/></nestedKey>'
            '<key name="code" constant="outer"/></generate></setup>'
        )
        setup = DescriptorParser.parse_xml(
            xml, Path("orders.xml"), None, "production", profile_loader=load_connection_profile
        )
        (orders,) = setup.sub_statements
        first, _, last = orders.sub_statements
        with patch("datamimic_ce.engine.runtime.tasks.generate.task.create_task") as create:
            GenerateTask(orders).pre_execute(mock_context)
        assert create.call_args_list == [call(first, mock_context.root, None), call(last, mock_context.root, None)]
        assert create.return_value.pre_execute.call_args_list == [call(mock_context), call(mock_context)]

    @pytest.mark.skip("Need rework with ray")
    @pytest.mark.parametrize(
        "multiprocessing,use_mp,has_mongodb_delete,expected_use_mp",
        [
            (True, False, False, True),  # Explicit multiprocessing
            (None, True, False, True),  # Default to context setting
            (None, True, True, False),  # MongoDB delete prevents MP
            (False, False, False, False),  # Explicitly disabled
        ],
    )
    def test_multiprocessing_decision(self, mock_context, multiprocessing, use_mp, has_mongodb_delete, expected_use_mp):
        """Test multiprocessing decision logic with proper mock objects."""
        # Create a mock GenerateStatement with spec
        mock_statement = MagicMock(spec=GenerateStatement)
        mock_statement.multiprocessing = multiprocessing
        mock_statement.declared_count = 100

        # Create a mock SetupContext with spec
        mock_context.use_mp = use_mp

        if has_mongodb_delete:
            # Create a mock MongoDBExporter with spec
            mock_mongo_exporter = MagicMock(spec=MongoDBExporter)
            exporters = ([(mock_mongo_exporter, "delete")], [])
        else:
            exporters = ([], [])

        # Create the GenerateTask with the mock_statement
        generate_task = GenerateTask(mock_statement)

        # Mock methods
        with (
            patch("datamimic_ce.engine.runtime.tasks.generate.task.create_exporter_list", return_value=exporters),
            patch.object(generate_task, "_mp_page_process") as mock_mp_process,
            patch.object(generate_task, "_sp_generate") as mock_sp_generate,
            patch.object(generate_task, "_calculate_default_page_size", return_value=100),
        ):
            generate_task.execute(mock_context)

            if expected_use_mp:
                mock_mp_process.assert_called_once()
                mock_sp_generate.assert_not_called()
            else:
                mock_mp_process.assert_not_called()
                mock_sp_generate.assert_called_once()

    @pytest.mark.skip("Need rework with ray")
    def test_sp_generate(self, generate_task, mock_context, mock_statement):
        """Test _sp_generate method."""
        with patch("datamimic_ce.engine.runtime.tasks.generate.task._geniter_single_process_generate") as mock_gen:
            mock_gen.return_value = {mock_statement.full_name: [{"field1": "value1"}]}
            result = generate_task._sp_generate(mock_context, 0, 10)
            assert result == {mock_statement.full_name: [{"field1": "value1"}]}
            mock_gen.assert_called_once()

    @pytest.mark.skip("Need rework with ray")
    def test_prepare_mp_generate_args(self, generate_task, mock_context):
        """Test _prepare_mp_generate_args method."""
        setup_ctx = mock_context
        single_process_execute_function = MagicMock()
        count = 1000
        num_processes = 4
        page_size = 100

        with patch("dill.dumps") as mock_dill_dumps:
            mock_dill_dumps.return_value = b"serialized_data"
            args_list = generate_task._prepare_mp_generate_args(
                setup_ctx,
                single_process_execute_function,
                count,
                num_processes,
                page_size,
            )
            assert len(args_list) == num_processes
            for args in args_list:
                assert len(args) == 8  # Number of arguments
                assert args[0] == setup_ctx
                assert args[1] == generate_task.statement
                assert isinstance(args[2], tuple)  # chunk_data
                assert args[3] == single_process_execute_function
                assert args[4] == b"serialized_data"  # namespace_functions
                assert isinstance(args[5], int)  # mp_idx
                assert args[6] == page_size
                assert isinstance(args[7], int)  # mp_chunk_size

    @pytest.mark.skip("Need rework with ray")
    def test_mp_page_process(self, generate_task, mock_context):
        """Test _mp_page_process method."""
        with (
            patch("multiprocessing.Pool") as mock_pool_class,
            patch.object(generate_task, "_prepare_mp_generate_args") as mock_prepare_args,
        ):
            mock_pool = mock_pool_class.return_value.__enter__.return_value
            # Mock args_list with tuples that have 8 elements
            mock_prepare_args.return_value = [
                (mock_context, generate_task.statement, (0, 100), MagicMock(), b"serialized_data", 1, 100, 250),
                (mock_context, generate_task.statement, (100, 200), MagicMock(), b"serialized_data", 2, 100, 250),
            ]
            mock_context.test_mode = False
            mock_context.memstore_manager.contain.return_value = False

            generate_task._mp_page_process(mock_context, 100, MagicMock())

            mock_pool.map.assert_called_once()
            mock_prepare_args.assert_called_once()

    @pytest.mark.skip("Need rework with ray")
    def test_execute_include(self):
        """Test execute_include static method with proper mock objects."""
        # Setup
        # Create a SetupStatement with an empty list of sub_statements
        setup_stmt = MagicMock(spec=SetupStatement)
        setup_stmt.sub_statements = []

        # Create a root context, which is a SetupContext
        root_context = MagicMock(spec=SetupContext)
        root_context.global_variables = {}

        # Create a parent context, which is a GenIterContext
        parent_context = MagicMock(spec=GenIterContext)
        parent_context.root = root_context
        parent_context.current_variables = {"var1": "value1"}
        parent_context.current_product = {"prod1": "value1"}

        # Mock the deepcopy to return a new mock of root_context
        copied_root_context = MagicMock(spec=SetupContext)
        copied_root_context.global_variables = {}

        with patch("copy.deepcopy", return_value=copied_root_context):
            # Execute
            SetupTask.execute_include(setup_stmt, parent_context)

        # Verify that update_with_stmt was called on the copied_root_context
        copied_root_context.update_with_stmt.assert_called_once_with(setup_stmt)

        # Now, test with sub_statements
        # Add a sub_statement to setup_stmt
        stmt = MagicMock()
        setup_stmt.sub_statements = [stmt]
        mock_task = MagicMock()
        with (
            patch("copy.deepcopy", return_value=copied_root_context),
            patch(
                "datamimic_ce.engine.runtime.tasks.setup.setup_task.create_task", return_value=mock_task
            ) as create_task,
        ):
            # Execute again
            SetupTask.execute_include(setup_stmt, parent_context)

        # Verify that the task dispatch was called with the correct arguments
        create_task.assert_called_with(stmt, copied_root_context)
        # Verify that task.execute was called with the copied_root_context
        mock_task.execute.assert_called_with(copied_root_context)

    @pytest.mark.parametrize(
        "chunk_size,data_count,expected",
        [
            (100, 0, []),
            (100, 50, [(0, 50)]),
            (100, 100, [(0, 100)]),
            (100, 150, [(0, 100), (100, 150)]),
            (100, 250, [(0, 100), (100, 200), (200, 250)]),
        ],
    )
    def test_get_chunk_indices_various(self, generate_task, chunk_size, data_count, expected):
        """Test _get_chunk_indices with various inputs."""
        indices = TestGenerateTask._get_chunk_indices(chunk_size, data_count)
        assert indices == expected

    def test_pre_execute_with_no_key_statements(self, generate_task, mock_context, mock_statement):
        """Test pre_execute when there are no KeyStatements."""
        mock_statement.direct_keys = ()

        with patch("datamimic_ce.engine.runtime.tasks.generate.task.create_task") as create_task:
            generate_task.pre_execute(mock_context)

        create_task.assert_not_called()

    @pytest.mark.skip("Need rework with ray")
    def test_execute_inner_generate(self, generate_task, mock_context, mock_statement):
        """Test execute method when called from an inner generate statement."""
        # Set context not to be SetupContext
        mock_context = MagicMock(spec=GenIterContext)
        mock_context.root = MagicMock()
        mock_context.report_logging = False

        with (
            patch.object(generate_task, "_determine_count", return_value=10) as mock_determine_count,
            patch.object(generate_task, "_sp_generate", return_value={"test_full_name": ["data"]}) as mock_sp_generate,
        ):
            result = generate_task.execute(mock_context)
            assert result == {"test_full_name": ["data"]}
            mock_determine_count.assert_called_once_with(mock_context)
            mock_sp_generate.assert_called_once_with(mock_context, 0, 10)

    def test_execute_exception_handling(self, generate_task, mock_context):
        """Test that execute method handles exceptions gracefully."""
        with (
            patch.object(generate_task, "_determine_count", side_effect=Exception("Test exception")),
            pytest.raises(Exception, match="Test exception"),
        ):
            generate_task.execute(mock_context)


def test_deliver_products_offers_the_targets_in_name_order():
    """The first matching store must be independent of the hash seed."""
    from types import SimpleNamespace

    from datamimic_ce.engine.io.api import Memstore
    from datamimic_ce.engine.io.exporters import session

    offered = []

    def contain(name):
        offered.append(name)
        return name != "m1"

    store = Memstore("m2")
    provider = SimpleNamespace(contain=contain, get_memstore=lambda name: store)
    scope = SimpleNamespace(_context=SimpleNamespace(memstore_manager=provider))
    delivery = ("rows", {"m3", "m1", "m2"}, [])
    session.deliver_products(scope, None, iter([delivery]))
    assert offered == ["m1", "m2"]
    assert store.get_data_by_type("rows") == []
