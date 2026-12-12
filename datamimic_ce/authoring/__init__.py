"""Canonical typed authoring API; concrete adapters are constructed lazily."""

from datamimic_ce.authoring.application.app import AuthoringApplication
from datamimic_ce.authoring.bootstrap import create_authoring_application, create_project_with_readme, init_project

__all__ = ["AuthoringApplication", "create_authoring_application", "create_project_with_readme", "init_project"]
