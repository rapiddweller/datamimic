# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Minimal IDE backend used by the Windows lifecycle proof; killed like an IDE would kill it."""

from __future__ import annotations

import sys
from pathlib import Path

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.domain.project_run import ProjectRunRequest

application = create_authoring_application(Path(sys.argv[1]))
print("ready", flush=True)
result = application.run_project(ProjectRunRequest(timeout_seconds=30))
print(result.outcome, result.exit_code, flush=True)
