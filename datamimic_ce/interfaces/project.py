from __future__ import annotations

import re
from pathlib import Path

from datamimic_ce.authoring import create_project_with_readme

README_TEMPLATE = """
# DATAMIMIC Project: {project_name}
This project was created using DATAMIMIC.

## Project Structure
- `data/`: Directory for input data files, like .ent.csv or .wgt.csv
- `script/`: Directory for input scripts or custom functions
- `output/`: Directory for generated output
- `config/`: Configuration files
- `datamimic.xml`: Main project descriptor file
- `acceptance/build.json`: Build expectations

## Initial Setup
The project starts with the same minimal descriptor and acceptance that `datamimic authoring init` writes,
which `datamimic authoring build .` proves as `ready`.

## Getting Started
1. Review and modify the `datamimic.xml` file to customize your data generation
2. Place any required input files in the `data/` directory
3. Verify the project using: `datamimic authoring build .`
4. Run the project using: `datamimic run datamimic.xml`
        """


def validate_project_name(name: str) -> bool:
    """Return whether a project name contains only letters, digits, dashes, and underscores."""
    return bool(re.match(r"^[a-zA-Z0-9_-]+$", name))


def create_project_structure(project_dir: Path, *, overwrite: bool = True) -> tuple[str, ...]:
    """Render the CLI README and report which starter files were overwritten."""
    readme = README_TEMPLATE.replace("{project_name}", project_dir.name)
    return create_project_with_readme(project_dir, readme, overwrite=overwrite)
