"""Shared contracts for domain generator metadata and transition rules."""

from dataclasses import dataclass

StateTransitionRule = tuple[str, str, float]


@dataclass(frozen=True)
class StateMachineDef:
    """Immutable state-machine definition shared by domain transitions."""

    rules: tuple[StateTransitionRule, ...]
    start: str | None = None


@dataclass(frozen=True)
class GeneratorParameter:
    """One constructor parameter as the registered generator class declares it."""

    name: str
    type: str
    default: str | None = None
    summary: str = ""


@dataclass(frozen=True)
class GeneratorCapability:
    name: str
    parameters: tuple[GeneratorParameter, ...]

    @staticmethod
    def parameter(name: str, type: str, default: str | None = None, summary: str = "") -> GeneratorParameter:
        """Create a parameter through the generator capability contract."""
        return GeneratorParameter(name=name, type=type, default=default, summary=summary)
