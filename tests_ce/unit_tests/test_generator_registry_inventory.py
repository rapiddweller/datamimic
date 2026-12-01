from datamimic_ce.domains.api import iter_generator_capabilities as domain_generator_capabilities
from datamimic_ce.domains.domain_core.contracts.generation import GeneratorCapability, GeneratorParameter
from datamimic_ce.domains.registry.generators import describe_generator_type, generator_namespace
from datamimic_ce.engine.runtime.api import iter_generator_capabilities as runtime_generator_capabilities


def test_builtin_generator_inventory_is_complete():
    assert list(generator_namespace()) == [
        "AcademicTitleGenerator",
        "BinaryGenerator",
        "BirthdateGenerator",
        "BooleanGenerator",
        "CNPJGenerator",
        "ColorGenerator",
        "CompanyNameGenerator",
        "CPFGenerator",
        "DataFakerGenerator",
        "DateTimeGenerator",
        "DepartmentNameGenerator",
        "DomainGenerator",
        "EANGenerator",
        "EmailAddressGenerator",
        "FamilyNameGenerator",
        "FloatGenerator",
        "GenderGenerator",
        "GivenNameGenerator",
        "HashGenerator",
        "IncrementGenerator",
        "IntegerGenerator",
        "NobilityTitleGenerator",
        "PasswordGenerator",
        "PhoneNumberGenerator",
        "PrefixedIdGenerator",
        "SectorGenerator",
        "SSNGenerator",
        "StateTransitionGenerator",
        "StreetNameGenerator",
        "StringGenerator",
        "TokenGenerator",
        "UrlGenerator",
        "UUIDGenerator",
    ]


def test_generator_capability_preserves_signature_order_and_uses_empty_fallback() -> None:
    class OrderedGenerator:
        def __init__(self, first: str, second: int = 2, *, third: bool = False) -> None: ...

    assert describe_generator_type(OrderedGenerator) == GeneratorCapability(
        name="OrderedGenerator",
        parameters=(
            GeneratorParameter(name="first", type="str"),
            GeneratorParameter(name="second", type="int", default="2"),
            GeneratorParameter(name="third", type="bool", default="False"),
        ),
    )
    assert describe_generator_type(dict) == GeneratorCapability(name="dict", parameters=())


def test_generator_capability_uses_neutral_values_for_unknown_annotations_and_defaults() -> None:
    class UntypedGenerator:
        def __init__(self, value, *, context: object) -> None: ...

    assert describe_generator_type(UntypedGenerator).parameters == (GeneratorParameter(name="value", type="any"),)


def test_generator_capability_reads_parameter_meaning_from_the_live_docstring() -> None:
    class DocumentedGenerator:
        """Generate a documented value.

        Parameters:
            width: Number of columns. A second sentence is not a capability summary.
            context: Runtime context, which is not an authoring parameter.
        """

        def __init__(self, context: object, width: int = 4) -> None: ...

    capability = describe_generator_type(DocumentedGenerator)
    assert capability.parameters == (
        GeneratorParameter(name="width", type="int", default="4", summary="Number of columns."),
    )


def test_builtin_typed_parameter_docstrings_provide_summaries() -> None:
    namespace = generator_namespace()
    expected = {
        "BooleanGenerator": {"prob_true"},
        "GenderGenerator": {"female_quota", "other_gender_quota"},
        "PasswordGenerator": {"length", "include_numbers", "include_uppercase", "include_special"},
    }
    for name, parameters in expected.items():
        details = {item.name: item.summary for item in describe_generator_type(namespace[name]).parameters}
        assert all(details.get(parameter) for parameter in parameters), (name, details)


def test_generator_capability_keeps_generic_annotations() -> None:
    class GenericGenerator:
        def __init__(self, names: tuple[str, ...] = (), limit: int | None = None) -> None: ...

    assert describe_generator_type(GenericGenerator).parameters == (
        GeneratorParameter(name="names", type="tuple[str, ...]", default="()"),
        GeneratorParameter(name="limit", type="int | None", default="None"),
    )


def test_generator_capability_prefers_the_init_docstring_over_the_class_docstring() -> None:
    class OverriddenGenerator:
        """Parameters:
        width: Class-level meaning.
        """

        def __init__(self, width: int = 4) -> None:
            """Parameters:
            width: Constructor-level meaning.
            """

    (parameter,) = describe_generator_type(OverriddenGenerator).parameters
    assert parameter.summary == "Constructor-level meaning."


def test_global_increment_remains_in_the_public_generator_capability_union() -> None:
    capability_list = [*domain_generator_capabilities(), *runtime_generator_capabilities()]
    names = [capability.name for capability in capability_list]
    capabilities = {capability.name: capability.parameters for capability in capability_list}

    assert len(names) == len(set(names))
    assert set(capabilities) == {*generator_namespace(), "GlobalIncrementGenerator", "SequenceTableGenerator"}
    assert capabilities["GlobalIncrementGenerator"] == ()
