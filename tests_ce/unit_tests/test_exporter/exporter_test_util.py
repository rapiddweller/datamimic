def generate_mock_data(total_records=3000, title="Mock Title", year=2020):
    """Generate mock data for testing."""
    return [{"id": f"movie_{i + 1}", "title": f"{title} {i + 1}", "year": year} for i in range(total_records)]


class MockSetupContext:
    def __init__(self, task_id, descriptor_dir):
        self.task_id = task_id
        self.descriptor_dir = descriptor_dir
        self.default_separator = ","
        self.default_line_separator = "\n"
        self.default_encoding = "utf-8"
        self.use_mp = False
        self.buffer_root = None
        self.buffer_marker = None

    def get_client_by_id(self, client_id):
        # Return a dummy client or data, replace MagicMock dependency
        return {"id": client_id, "data": "mock_client_data"}


def make_exporter(cls, *, setup_context, product_name, chunk_size=None, encoding=None, export_uri=None, **params):
    """Construct a buffered exporter through its scalar configuration."""
    from datamimic_ce.engine.io.exporters.core.exporter_config import ExporterConfig

    config = ExporterConfig(
        product_name=product_name,
        chunk_size=chunk_size,
        encoding=encoding,
        export_uri=export_uri,
        default_encoding=setup_context.default_encoding,
        default_separator=setup_context.default_separator,
        default_line_separator=setup_context.default_line_separator,
        descriptor_dir=setup_context.descriptor_dir,
        buffer_root=setup_context.buffer_root,
        buffer_marker=setup_context.buffer_marker,
        task_id=setup_context.task_id,
        use_mp=setup_context.use_mp,
    )
    return cls(config, params)
