"""Canonical typed authoring API; concrete adapters are constructed lazily."""

from datamimic_ce.authoring.application.app import AuthoringApplication
from datamimic_ce.authoring.application.queries import ModelInspection
from datamimic_ce.authoring.bootstrap import (
    create_authoring_application,
    create_project_with_readme,
    init_project,
    open_model_inspection,
)

__all__ = [
    "AuthoringApplication",
    "ModelInspection",
    "create_authoring_application",
    "create_project_with_readme",
    "init_project",
    "open_model_inspection",
]
