# Python import paths: 4.3 to 5.0

CE 5.0 has no import shims. A 4.3 import path that moved raises `ModuleNotFoundError`. This page maps every
supported 4.3 import to its 5.0 path.

## Scope

A path is supported when the 4.3 README, the 4.3 docs or a shipped 4.3 demo imports it, or when it is a public
module of the packages listed below. Every row was checked: the 5.0 module imports and holds each named object.
The check compared the `4.3.0` tag with this branch.

- The 4.3 packages `datamimic_ce.model`, `parsers`, `tasks` and `statements` are not in the table. No 4.3 document
  or demo imports them. They are engine internals and moved into `datamimic_ce.engine.dsl` and
  `datamimic_ce.engine.runtime`. They have no supported 5.0 path.
- `datamimic_ce.authoring` is replaced by the Build contract. See
  [CE Authoring and Errors migration](authoring-errors.md).
- A 4.3 module that still exists in 5.0 with the same names (for example `datamimic_ce.domains.finance.*`,
  `datamimic_ce.domains.healthcare.*` and `datamimic_ce.domains.facade`) did not move. One exception:
  `datamimic_ce.domains.domain_core.base_entity.stringify_if_entity` is removed.
- The `datamimic` and `datamimic-mcp` console commands keep their names. Their modules moved from
  `datamimic_ce.cli` and `datamimic_ce.mcp.cli` to `datamimic_ce.interfaces.cli` and
  `datamimic_ce.interfaces.mcp.cli`. Do not import the CLI modules.
- `datamimic_ce._compat` is removed. Use `enum.StrEnum` and `typing.assert_never` (Python 3.11 or newer).

## The main imports

| 4.3 import | 5.0 import |
|---|---|
| `from datamimic_ce.datamimic import DataMimic` | `from datamimic_ce.interfaces.python.datamimic import DataMimic` |
| `from datamimic_ce.data_mimic_test import DataMimicTest` | `from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest` |
| `from datamimic_ce.factory.datamimic_test_factory import DataMimicTestFactory` | `from datamimic_ce.interfaces.python.factory import DataMimicTestFactory` |
| `from datamimic_ce.factory.factory_config import FactoryConfig` | `from datamimic_ce.engine.runtime.contracts import FactoryConfig` |
| `from datamimic_ce.contexts.context import Context` | `from datamimic_ce.engine.runtime.contexts.context import Context` |
| `from datamimic_ce.contexts.setup_context import SetupContext` | `from datamimic_ce.engine.runtime.contexts.context import SetupContext` |
| `from datamimic_ce.converter.converter import Converter` | `from datamimic_ce.domains.api import Converter` |
| `from datamimic_ce.converter.custom_converter import CustomConverter` | `from datamimic_ce.domains.api import CustomConverter` |
| `from datamimic_ce.domains.domain_core.base_literal_generator import BaseLiteralGenerator` | unchanged; or `from datamimic_ce.domains.api import BaseLiteralGenerator` |
| `from datamimic_ce.clients.database_client import DatabaseClient` | `from datamimic_ce.engine.io.clients.database_client import DatabaseClient` |
| `from datamimic_ce.logger import logger` | `from datamimic_ce.engine.runtime.logging import logger` |
| `from datamimic_ce.config import settings` | `from datamimic_ce.engine.runtime.lifecycle.config import get_settings`, then `get_settings()` |
| `from datamimic_ce.utils.file_util import FileUtil` | `from datamimic_ce.engine.io.files.readers import FileUtil` |
| `from datamimic_ce.domains.common.services import PersonService` | `from datamimic_ce.domains.api import PersonService` |
| `from datamimic_ce.domains.common.models.demographic_config import DemographicConfig` | `from datamimic_ce.domains.api import DemographicConfig` |

`datamimic_ce.domains.api` is the forward contract for domain services, generator base classes and converters.
Prefer it to the deep module paths below.

## Complete path table

Each row names the 4.3 module, its 5.0 module and the objects that moved. Where a 4.3 module splits, it has more
than one row.

### `datamimic_ce.datamimic`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.datamimic` | `datamimic_ce.interfaces.python.datamimic` | `DataMimic` |

### `datamimic_ce.data_mimic_test`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.data_mimic_test` | `datamimic_ce.interfaces.python.data_mimic_test` | `DataMimicTest` |

### `datamimic_ce.factory.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.factory.datamimic_test_factory` | `datamimic_ce.interfaces.python.factory` | `DataMimicTestFactory` |
| `datamimic_ce.factory.factory_config` | `datamimic_ce.engine.runtime.contracts` | `FactoryConfig` |

### `datamimic_ce.contexts.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.contexts.context` | `datamimic_ce.engine.runtime.contexts.context` | `Context` |
| `datamimic_ce.contexts.context` | `datamimic_ce.engine.runtime.scripting.evaluation` | `DotableDict` |
| `datamimic_ce.contexts.demographic_context` | `datamimic_ce.engine.runtime.contexts.demographic_context` | `DemographicContext` |
| `datamimic_ce.contexts.expression_globals` | `datamimic_ce.engine.runtime.scripting.expression_globals` | `expression_globals` |
| `datamimic_ce.contexts.geniter_context` | `datamimic_ce.engine.runtime.contexts.geniter_context` | `GenIterContext` |
| `datamimic_ce.contexts.setup_context` | `datamimic_ce.engine.runtime.contexts.context` | `SetupContext` |

### `datamimic_ce.converter.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.converter.append_converter` | `datamimic_ce.domains.shared.converters.text.append_converter` | `AppendConverter` |
| `datamimic_ce.converter.converter` | `datamimic_ce.domains.shared.converters.base.converter` | `Converter` |
| `datamimic_ce.converter.custom_converter` | `datamimic_ce.domains.shared.converters.structural.custom_converter` | `CustomConverter` |
| `datamimic_ce.converter.cut_length_converter` | `datamimic_ce.domains.shared.converters.text.cut_length_converter` | `CutLengthConverter` |
| `datamimic_ce.converter.date2timestamp_converter` | `datamimic_ce.domains.shared.converters.temporal.date2timestamp_converter` | `Date2TimestampConverter` |
| `datamimic_ce.converter.date_format_converter` | `datamimic_ce.domains.shared.converters.temporal.date_format_converter` | `DateFormatConverter` |
| `datamimic_ce.converter.hash_converter` | `datamimic_ce.domains.shared.converters.privacy.hash_converter` | `HashConverter` |
| `datamimic_ce.converter.java_hash_converter` | `datamimic_ce.domains.shared.converters.privacy.java_hash_converter` | `JavaHashConverter` |
| `datamimic_ce.converter.lower_case_converter` | `datamimic_ce.domains.shared.converters.text.lower_case_converter` | `LowerCaseConverter` |
| `datamimic_ce.converter.mask_converter` | `datamimic_ce.domains.shared.converters.privacy.mask_converter` | `MaskConverter` |
| `datamimic_ce.converter.middle_mask_converter` | `datamimic_ce.domains.shared.converters.privacy.middle_mask_converter` | `MiddleMaskConverter` |
| `datamimic_ce.converter.remove_none_or_empty_element_converter` | `datamimic_ce.domains.shared.converters.structural.remove_none_or_empty_element_converter` | `RemoveNoneOrEmptyElementConverter` |
| `datamimic_ce.converter.substring_converter` | `datamimic_ce.domains.shared.converters.text.substring_converter` | `SubstringConverter` |
| `datamimic_ce.converter.timestamp2date_converter` | `datamimic_ce.domains.shared.converters.temporal.timestamp2date_converter` | `Timestamp2DateConverter` |
| `datamimic_ce.converter.upper_case_converter` | `datamimic_ce.domains.shared.converters.text.upper_case_converter` | `UpperCaseConverter` |

### `datamimic_ce.clients.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.clients.client` | `datamimic_ce.engine.io.clients.client` | `Client` |
| `datamimic_ce.clients.database_client` | `datamimic_ce.engine.io.clients.database_client` | `DatabaseClient` |
| `datamimic_ce.clients.mongodb_client` | `datamimic_ce.engine.io.clients.mongodb_client` | `MongoDBClient` |
| `datamimic_ce.clients.rdbms_client` | `datamimic_ce.engine.io.clients.rdbms_client` | `RdbmsClient` |
| `datamimic_ce.clients.sql_dialect` | `datamimic_ce.engine.io.clients.sql_dialect` | `DialectRules`, `count_query`, `column_probe_query`, `SelectorPage`, `selector_page`, `split_script` |

### `datamimic_ce.connection_config.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.connection_config.connection_config_base` | `datamimic_ce.engine.io.connection_config.connection_config_base` | `ConnectionConfig` |
| `datamimic_ce.connection_config.mongodb_connection_config` | `datamimic_ce.engine.io.connection_config.mongodb_connection_config` | `MongoDBConnectionConfig` |
| `datamimic_ce.connection_config.rdbms_connection_config` | `datamimic_ce.engine.io.connection_config.rdbms_connection_config` | `RdbmsConnectionConfig` |

### `datamimic_ce.constants.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.constants.attribute_constants` | `datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants` | all constants |
| `datamimic_ce.constants.convention_constants` | `datamimic_ce.engine.dsl.vocabulary.constants.convention_constants` | all constants |
| `datamimic_ce.constants.data_type_constants` | `datamimic_ce.engine.dsl.vocabulary.constants.data_type_constants` | all constants |
| `datamimic_ce.constants.element_constants` | `datamimic_ce.engine.dsl.vocabulary.constants.element_constants` | all constants |
| `datamimic_ce.constants.exporter_constants` | `datamimic_ce.engine.dsl.vocabulary.constants.exporter_constants` | all constants |

### `datamimic_ce.enums.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.enums.converter_enums` | `datamimic_ce.engine.dsl.vocabulary.enums.converter_enums` | `ConverterEnum`, `SupportHash`, `SupportOutputFormat` |
| `datamimic_ce.enums.dbms_enums` | `datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums` | `Dbms` |
| `datamimic_ce.enums.distribution_enums` | `datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums` | `NumberDistribution`, `SourceDistribution` |
| `datamimic_ce.enums.faker_enums` | `datamimic_ce.engine.dsl.vocabulary.enums.faker_enums` | `UnsupportedMethod` |
| `datamimic_ce.enums.operation_enums` | `datamimic_ce.engine.dsl.targets` | `ExportOperation` |

### `datamimic_ce.exporters.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.exporters.console_exporter` | `datamimic_ce.engine.io.exporters.diagnostics.console_exporter` | `ConsoleExporter` |
| `datamimic_ce.exporters.csv_exporter` | `datamimic_ce.engine.io.exporters.formats.csv_exporter` | `CSVExporter` |
| `datamimic_ce.exporters.database_exporter` | `datamimic_ce.engine.io.exporters.database.database_exporter` | `DatabaseExporter` |
| `datamimic_ce.exporters.dbunit_exporter` | `datamimic_ce.engine.io.exporters.formats.dbunit_exporter` | `DbUnitExporter` |
| `datamimic_ce.exporters.exporter` | `datamimic_ce.engine.io.contracts` | `Exporter` |
| `datamimic_ce.exporters.exporter_config` | `datamimic_ce.engine.io.exporters.core.exporter_config` | `ExporterConfig` |
| `datamimic_ce.exporters.exporter_state_manager` | `datamimic_ce.engine.io.exporters.core.exporter_state_manager` | `ExporterStateManager`, `ExporterStateStorage` |
| `datamimic_ce.exporters.exporter_util` | `datamimic_ce.engine.io.exporters.registry` | `buffered_exporter_names` |
| `datamimic_ce.exporters.fixed_width_exporter` | `datamimic_ce.engine.io.exporters.formats.fixed_width_exporter` | `FixedWidthExporter` |
| `datamimic_ce.exporters.json_exporter` | `datamimic_ce.engine.io.exporters.formats.json_exporter` | `DateTimeEncoder`, `JsonExporter` |
| `datamimic_ce.exporters.log_exporter` | `datamimic_ce.engine.io.exporters.diagnostics.log_exporter` | `LogExporter` |
| `datamimic_ce.exporters.memstore` | `datamimic_ce.engine.io.memstore` | `Memstore` |
| `datamimic_ce.exporters.mongodb_exporter` | `datamimic_ce.engine.io.exporters.database.mongodb_exporter` | `MongoDBExporter` |
| `datamimic_ce.exporters.test_result_exporter` | `datamimic_ce.engine.io.exporters.diagnostics.test_result_exporter` | `TestResultExporter` |
| `datamimic_ce.exporters.txt_exporter` | `datamimic_ce.engine.io.exporters.formats.txt_exporter` | `TXTExporter` |
| `datamimic_ce.exporters.unified_buffered_exporter` | `datamimic_ce.engine.io.exporters.core.unified_buffered_exporter` | `ExporterError`, `BufferFileError`, `ExportError`, `UnifiedBufferedExporter` |
| `datamimic_ce.exporters.xlsx_exporter` | `datamimic_ce.engine.io.exporters.formats.xlsx_exporter` | `XLSXExporter` |
| `datamimic_ce.exporters.xml_exporter` | `datamimic_ce.engine.io.exporters.core.unified_buffered_exporter` | `ExporterError` |
| `datamimic_ce.exporters.xml_exporter` | `datamimic_ce.engine.io.exporters.formats.xml_exporter` | `XMLExporter` |

### `datamimic_ce.data_sources.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.data_sources.chunk_source_reader` | `datamimic_ce.engine.runtime.tasks.sources.chunk_source_reader` | `ChunkSourceReader` |
| `datamimic_ce.data_sources.data_source_pagination` | `datamimic_ce.engine.io.contracts` | `DataSourcePagination` |
| `datamimic_ce.data_sources.data_source_registry` | `datamimic_ce.engine.runtime.tasks.sources.variable` | `VariableSourcePlan` |
| `datamimic_ce.data_sources.weighted_data_source` | `datamimic_ce.engine.io.data_sources.weighted_data_source` | `WeightedDataSource` |
| `datamimic_ce.data_sources.weighted_entity_data_source` | `datamimic_ce.engine.io.data_sources.weighted_entity_data_source` | `WeightedEntityDataSource` |

### `datamimic_ce.product_storage.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.product_storage.memstore_manager` | `datamimic_ce.engine.runtime.storage.memstore_manager` | `MemstoreManager` |

### `datamimic_ce.services.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.services.source_script_evaluator` | `datamimic_ce.engine.runtime.scripting.evaluation` | `interpolate_variables`, `evaluate_source_template` |

### `datamimic_ce.mcp.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.mcp.cli` | `datamimic_ce.interfaces.mcp.cli` | `Transport`, `LogLevel`, `serve` |
| `datamimic_ce.mcp.server` | `datamimic_ce.interfaces.mcp.server` | `MountableApplication`, `APIKeyMiddleware`, `create_server`, `build_sse_app`, `mount_mcp` |

### `datamimic_ce.utils.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.utils.demo_util` | `datamimic_ce.interfaces.demo` | `handle_demo`, `demo_autocomplete` |
| `datamimic_ce.utils.dict_util` | `datamimic_ce.engine.runtime.contexts.records` | `dict_nested_update` |
| `datamimic_ce.utils.distribution_sampling` | `datamimic_ce.randomness` | `cumulated_index` |
| `datamimic_ce.utils.file_content_storage` | `datamimic_ce.engine.io.files.cache` | `FileContentStorage` |
| `datamimic_ce.utils.file_util` | `datamimic_ce.engine.io.files.readers` | `FileUtil` |
| `datamimic_ce.utils.logging_util` | `datamimic_ce.engine.runtime.logging` | `log_system_info`, `gen_timer` |
| `datamimic_ce.utils.luhn_util` | `datamimic_ce.domains.finance.luhn` | `luhn_check_digit` |
| `datamimic_ce.utils.number_sequences` | `datamimic_ce.domains.shared.literal_generators.numeric.number_sequences` | `finite_number_sequence_capacity`, `build_number_sequence` |
| `datamimic_ce.utils.process_util` | `datamimic_ce.engine.runtime.process_titles` | `set_process_title`, `bootstrap_process_title`, `set_main_process_title`, `set_generate_worker_process_title` |
| `datamimic_ce.utils.secure_xml` | `datamimic_ce.engine.dsl.parsers.input.xml` | `DTDForbiddenError`, `parse_xml_source`, `parse_xml_file` |
| `datamimic_ce.utils.system_util` | `datamimic_ce.engine.runtime.logging` | `format_memory_size`, `log_memory_info` |
| `datamimic_ce.utils.timeseries` | `datamimic_ce.engine.dsl.model.generation.timeseries` | `TimeSeriesNamespace`, `TimeSeriesConfig` |
| `datamimic_ce.utils.unique_sampling` | `datamimic_ce.engine.io.data_sources.selection` | `unique_values`, `unique_value_iter` |
| `datamimic_ce.utils.version_util` | `datamimic_ce.domains.domain_core.runtime.determinism` | `get_datamimic_lib_version` |

### `datamimic_ce.workers.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.workers.generate_worker` | `datamimic_ce.engine.runtime.tasks.generate.workers.generate_worker` | `GenerateWorker` |
| `datamimic_ce.workers.multiprocessing_generate_worker` | `datamimic_ce.engine.runtime.tasks.generate.workers.multiprocessing_generate_worker` | `MultiprocessingGenerateWorker` |

### `datamimic_ce.domains.*`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.domains.address.service` | `datamimic_ce.domains.shared.use_cases.address_api` | `AddressRequest`, `generate` |
| `datamimic_ce.domains.common.demographics.api` | `datamimic_ce.domains.shared.demographics.api` | `build_sampler_with_profile_groups` |
| `datamimic_ce.domains.common.demographics.loader` | `datamimic_ce.domains.shared.demographics.loader` | `DemographicProfileError`, `load_demographic_profile` |
| `datamimic_ce.domains.common.demographics.profile` | `datamimic_ce.domains.shared.demographics.profile` | `normalize_sex`, `DemographicProfileId`, `DemographicAgeBand`, `DemographicConditionRate`, `DemographicProfile` |
| `datamimic_ce.domains.common.demographics.profile_meta` | `datamimic_ce.domains.shared.demographics.profile_meta` | `lookup_profile_row`, `profile_group_refs` |
| `datamimic_ce.domains.common.demographics.sampler` | `datamimic_ce.domains.shared.demographics.sampler` | `MaskBoundsError`, `GroupRegistry`, `load_group_table`, `compose_weights`, `DemographicSample`, `DemographicSampler` |
| `datamimic_ce.domains.common.examples.generate_address` | `datamimic_ce.resources.examples.generate_address` | `generate_address`, `generate_batch_address` |
| `datamimic_ce.domains.common.examples.generate_cities` | `datamimic_ce.resources.examples.generate_cities` | `generate_cities` |
| `datamimic_ce.domains.common.examples.generate_companies` | `datamimic_ce.resources.examples.generate_companies` | `generate_companies` |
| `datamimic_ce.domains.common.examples.generate_countries` | `datamimic_ce.resources.examples.generate_countries` | `generate_countries` |
| `datamimic_ce.domains.common.examples.generate_people` | `datamimic_ce.resources.examples.generate_people` | `generate_people` |
| `datamimic_ce.domains.common.examples.generate_people_demographics` | `datamimic_ce.resources.examples.generate_people_demographics` | `generate_seeded_people`, `generate_people_age_range` |
| `datamimic_ce.domains.common.generators.address_generator` | `datamimic_ce.domains.shared.generators.address_generator` | `AddressRow`, `AddressGenerator` |
| `datamimic_ce.domains.common.generators.city_generator` | `datamimic_ce.domains.shared.generators.city_generator` | `CityGenerator` |
| `datamimic_ce.domains.common.generators.company_generator` | `datamimic_ce.domains.shared.generators.company_generator` | `CompanyGenerator` |
| `datamimic_ce.domains.common.generators.country_generator` | `datamimic_ce.domains.shared.generators.country_generator` | `CountryGenerator` |
| `datamimic_ce.domains.common.generators.person_generator` | `datamimic_ce.domains.shared.generators.person_generator` | `PersonGenerator` |
| `datamimic_ce.domains.common.literal_generators.academic_title_generator` | `datamimic_ce.domains.shared.literal_generators.person.academic_title_generator` | `AcademicTitleGenerator` |
| `datamimic_ce.domains.common.literal_generators.binary_generator` | `datamimic_ce.domains.shared.literal_generators.primitives.binary_generator` | `BinaryGenerator` |
| `datamimic_ce.domains.common.literal_generators.birthdate_generator` | `datamimic_ce.domains.shared.literal_generators.temporal.birthdate_generator` | `BirthdateGenerator` |
| `datamimic_ce.domains.common.literal_generators.boolean_generator` | `datamimic_ce.domains.shared.literal_generators.primitives.boolean_generator` | `BooleanGenerator` |
| `datamimic_ce.domains.common.literal_generators.cnpj_generator` | `datamimic_ce.domains.shared.literal_generators.identity.codes.cnpj_generator` | `CNPJGenerator` |
| `datamimic_ce.domains.common.literal_generators.color_generators` | `datamimic_ce.domains.shared.literal_generators.primitives.color_generators` | `ColorGenerator` |
| `datamimic_ce.domains.common.literal_generators.company_name_generator` | `datamimic_ce.domains.shared.literal_generators.business.company_name_generator` | `CompanyNameGenerator` |
| `datamimic_ce.domains.common.literal_generators.cpf_generator` | `datamimic_ce.domains.shared.literal_generators.identity.codes.cpf_generator` | `CPFGenerator` |
| `datamimic_ce.domains.common.literal_generators.data_faker_generator` | `datamimic_ce.domains.shared.literal_generators.primitives.data_faker_generator` | `DataFakerGenerator` |
| `datamimic_ce.domains.common.literal_generators.datetime_generator` | `datamimic_ce.domains.shared.literal_generators.temporal.datetime_generator` | `DateTimeGenerator` |
| `datamimic_ce.domains.common.literal_generators.department_name_generator` | `datamimic_ce.domains.shared.literal_generators.business.department_name_generator` | `DepartmentNameGenerator` |
| `datamimic_ce.domains.common.literal_generators.domain_generator` | `datamimic_ce.domains.shared.literal_generators.contact.domain_generator` | `DomainGenerator` |
| `datamimic_ce.domains.common.literal_generators.ean_generator` | `datamimic_ce.domains.shared.literal_generators.identity.codes.ean_generator` | `EANGenerator` |
| `datamimic_ce.domains.common.literal_generators.email_address_generator` | `datamimic_ce.domains.shared.literal_generators.contact.email_address_generator` | `EmailAddressGenerator` |
| `datamimic_ce.domains.common.literal_generators.family_name_generator` | `datamimic_ce.domains.shared.literal_generators.person.family_name_generator` | `FamilyNameGenerator` |
| `datamimic_ce.domains.common.literal_generators.float_generator` | `datamimic_ce.domains.shared.literal_generators.numeric.float_generator` | `FloatGenerator` |
| `datamimic_ce.domains.common.literal_generators.gender_generator` | `datamimic_ce.domains.shared.literal_generators.person.gender_generator` | `GenderGenerator` |
| `datamimic_ce.domains.common.literal_generators.generator_util` | `datamimic_ce.engine.runtime.tasks.values.construction.factory` | `GeneratorUtil` |
| `datamimic_ce.domains.common.literal_generators.given_name_generator` | `datamimic_ce.domains.shared.literal_generators.person.given_name_generator` | `GivenNameGenerator` |
| `datamimic_ce.domains.common.literal_generators.global_increment_generator` | `datamimic_ce.engine.runtime.storage.global_increment` | `GlobalIncrementRegistry` |
| `datamimic_ce.domains.common.literal_generators.global_increment_generator` | `datamimic_ce.engine.runtime.tasks.values.construction.global_increment` | `GlobalIncrementGenerator` |
| `datamimic_ce.domains.common.literal_generators.hash_generator` | `datamimic_ce.domains.shared.literal_generators.identity.security.hash_generator` | `HashGenerator` |
| `datamimic_ce.domains.common.literal_generators.increment_generator` | `datamimic_ce.domains.shared.literal_generators.numeric.increment_generator` | `IncrementGenerator` |
| `datamimic_ce.domains.common.literal_generators.integer_generator` | `datamimic_ce.domains.shared.literal_generators.numeric.integer_generator` | `IntegerGenerator` |
| `datamimic_ce.domains.common.literal_generators.nobility_title_generator` | `datamimic_ce.domains.shared.literal_generators.person.nobility_title_generator` | `NobilityTitleGenerator` |
| `datamimic_ce.domains.common.literal_generators.password_generator` | `datamimic_ce.domains.shared.literal_generators.identity.security.password_generator` | `PasswordGenerator` |
| `datamimic_ce.domains.common.literal_generators.phone_number_generator` | `datamimic_ce.domains.shared.generators.phone_number_generator` | `PhoneNumberGenerator` |
| `datamimic_ce.domains.common.literal_generators.prefixed_id_generator` | `datamimic_ce.domains.shared.literal_generators.identity.keys.prefixed_id_generator` | `PrefixedIdGenerator` |
| `datamimic_ce.domains.common.literal_generators.sector_generator` | `datamimic_ce.domains.shared.literal_generators.business.sector_generator` | `SectorGenerator` |
| `datamimic_ce.domains.common.literal_generators.sequence_table_generator` | `datamimic_ce.engine.runtime.tasks.values.construction.sequence_table` | `SequenceTableGenerator` |
| `datamimic_ce.domains.common.literal_generators.ssn_generator` | `datamimic_ce.domains.shared.literal_generators.identity.codes.ssn_generator` | `SSNGenerator` |
| `datamimic_ce.domains.common.literal_generators.state_transition_generator` | `datamimic_ce.domains.domain_core.contracts.generation` | `StateMachineDef` |
| `datamimic_ce.domains.common.literal_generators.state_transition_generator` | `datamimic_ce.domains.shared.literal_generators.primitives.state_transition_generator` | `StateTransitionGenerator` |
| `datamimic_ce.domains.common.literal_generators.street_name_generator` | `datamimic_ce.domains.shared.literal_generators.contact.street_name_generator` | `StreetNameGenerator` |
| `datamimic_ce.domains.common.literal_generators.string_generator` | `datamimic_ce.domains.shared.literal_generators.primitives.string_generator` | `StringGenerator` |
| `datamimic_ce.domains.common.literal_generators.token_generator` | `datamimic_ce.domains.shared.literal_generators.identity.security.token_generator` | `TokenGenerator` |
| `datamimic_ce.domains.common.literal_generators.url_generator` | `datamimic_ce.domains.shared.literal_generators.contact.url_generator` | `UrlGenerator` |
| `datamimic_ce.domains.common.literal_generators.uuid_generator` | `datamimic_ce.domains.shared.literal_generators.identity.keys.uuid_generator` | `UUIDGenerator` |
| `datamimic_ce.domains.common.locale_registry` | `datamimic_ce.domains.shared.datasets.locale_registry` | `dataset_code_for_locale`, `get_postal_code_format`, `get_patient_condition_overrides` |
| `datamimic_ce.domains.common.models.address` | `datamimic_ce.domains.shared.models.address` | `Address` |
| `datamimic_ce.domains.common.models.city` | `datamimic_ce.domains.shared.models.city` | `City` |
| `datamimic_ce.domains.common.models.company` | `datamimic_ce.domains.shared.models.company` | `Company` |
| `datamimic_ce.domains.common.models.country` | `datamimic_ce.domains.shared.models.country` | `Country` |
| `datamimic_ce.domains.common.models.demographic_config` | `datamimic_ce.domains.shared.demographics.config` | `DemographicConfig` |
| `datamimic_ce.domains.common.models.person` | `datamimic_ce.domains.shared.models.person` | `Person` |
| `datamimic_ce.domains.common.profile_components` | `datamimic_ce.domains.shared.datasets.profile_components` | `resolve_component_profile` |
| `datamimic_ce.domains.common.services.address_service` | `datamimic_ce.domains.shared.services.address_service` | `AddressService` |
| `datamimic_ce.domains.common.services.city_service` | `datamimic_ce.domains.shared.services.city_service` | `CityService` |
| `datamimic_ce.domains.common.services.company_service` | `datamimic_ce.domains.shared.services.company_service` | `CompanyService` |
| `datamimic_ce.domains.common.services.country_service` | `datamimic_ce.domains.shared.services.country_service` | `CountryService` |
| `datamimic_ce.domains.common.services.person_service` | `datamimic_ce.domains.shared.services.person_service` | `PersonService` |
| `datamimic_ce.domains.determinism` | `datamimic_ce.domains.domain_core.runtime.determinism` | `DeterminismProof`, `canonicalize`, `canonical_json`, `hash_bytes`, `determinism_proof`, `stable_uuid`, `derive_seed`, `mix_seed`, `derive_profile_seed`, `compute_provenance_hash`, `frozen_clock`, `RandomLike`, `with_rng` |
| `datamimic_ce.domains.doctor.service` | `datamimic_ce.domains.healthcare.use_cases.doctor_api` | `DoctorRequest`, `generate` |
| `datamimic_ce.domains.domain_core.attribute_catalog` | `datamimic_ce.domains.domain_core.contracts.attribute_catalog` | `FieldSpec`, `EntitySchema`, `field`, `group`, `address_group` |
| `datamimic_ce.domains.domain_core.entity_registry` | `datamimic_ce.domains.registry.entities` | `EntitySpec`, `auto_register_entities`, `list_entity_specs`, `get_entity_spec` |
| `datamimic_ce.domains.domain_core.generator_registry` | `datamimic_ce.domains.registry.generators` | `auto_register_generators`, `generator_namespace` |
| `datamimic_ce.domains.exceptions` | `datamimic_ce.errors.base` | `DomainError` |
| `datamimic_ce.domains.locales` | `datamimic_ce.domains.shared.datasets.locales` | `LocalePack`, `load_locale` |
| `datamimic_ce.domains.patient.service` | `datamimic_ce.domains.healthcare.use_cases.patient_api` | `PatientRequest`, `generate` |
| `datamimic_ce.domains.person.service` | `datamimic_ce.domains.shared.use_cases.person_api` | `PersonRequest`, `generate` |
| `datamimic_ce.domains.schema_registry` | `datamimic_ce.domains.registry.schema` | `load_schema`, `validate_payload` |
| `datamimic_ce.domains.utils.dataset_loader` | `datamimic_ce.domains.shared.datasets.loader` | `pick_one_weighted`, `pick_weighted_from_headered_csv`, `sample_weighted_no_replacement`, `load_weighted_values_try_dataset` |
| `datamimic_ce.domains.utils.dataset_path` | `datamimic_ce.domains.domain_core.datasets.path` | `is_strict_dataset_mode`, `repo_root`, `domain_data_root`, `dataset_path` |
| `datamimic_ce.domains.utils.rng_uuid` | `datamimic_ce.domains.domain_core.runtime.rng_uuid` | `uuid4_from_random` |
| `datamimic_ce.domains.utils.supported_datasets` | `datamimic_ce.domains.domain_core.datasets.catalog` | `compute_supported_datasets` |

### `datamimic_ce.logger` and `datamimic_ce.config`

| 4.3 module | 5.0 module | Names |
|---|---|---|
| `datamimic_ce.logger` | `datamimic_ce.engine.runtime.logging` | `logger`, `setup_logger` |
| `datamimic_ce.config` | `datamimic_ce.engine.runtime.lifecycle.config` | `Settings`, `get_settings` (replaces the module-level settings object) |

## Removed without a direct replacement

These names have no 5.0 definition. The note names the closest 5.0 object when one exists; check its behavior before you switch.

| 4.3 name | Note |
|---|---|
| `datamimic_ce.domains.common.locale_registry.get_dataset_code_override` | Related: `dataset_code_for_locale` in `datamimic_ce.domains.shared.datasets.locale_registry`. |
| `datamimic_ce.domains.common.locale_registry.iter_locale_dataset_overrides` | Related: `LOCALE_DATASET_OVERRIDES` in the same 5.0 module. |
| `datamimic_ce.domains.utils.dataset_path.reset_dataset_fallback_log` | None. |
| `datamimic_ce.domains.utils.dataset_loader.pick_one_weighted_no_repeat` | None. Related: `sample_weighted_no_replacement`. |
| `datamimic_ce.domains.domain_core.entity_registry.get_entity_service_class` | Related: `get_entity_service_factory` in `datamimic_ce.domains.registry.entities`. |
| `datamimic_ce.domains.domain_core.base_entity.stringify_if_entity` | None. |
| `datamimic_ce.data_sources.data_source_registry.DataSourceRegistry` | None. IO owns source binding (`SourceScope`). |
| `datamimic_ce.exporters.exporter_util.ExporterUtil` and `custom_serializer` | None. |
| `datamimic_ce.utils.dict_util.sanitize_dict` | None. |
| `datamimic_ce.utils.object_util.ObjectUtil`, `string_util.StringUtil`, `domain_class_util.DomainClassUtil` | None. |
| `datamimic_ce.utils.xml_util.XMLValidator` and `safe_parse_generator_param` | None. |
| `datamimic_ce.utils.version_util.get_last_commit_info` | None. `get_datamimic_lib_version` moved (see table). |
| `datamimic_ce.workers.ray_generate_worker.RayGenerateWorker` | None. |
| `datamimic_ce.cli` `scaffold`, and the scaffold and check helpers of `cli_authoring` and `cli_presenter` | Use `datamimic authoring`. See [CE Authoring and Errors migration](authoring-errors.md). |

The 4.3 `datamimic_ce.domains.common.examples.*` modules are now `datamimic_ce.resources.examples.*` (see the table).
