from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from datamimic_ce.errors import invalid_dataset_error

logger = logging.getLogger("DATAMIMIC")

"""
Centralized helpers for locating domain datasets.

WHY: Many modules were using `Path(__file__).parents[3] / "domain_data" / ...`.
This is brittle and duplicated (violates SPOT/DRY). We provide a single
resolution function so paths are easy to maintain and extend (e.g., env override).
"""


DOMAIN_DATA_DIRNAME = "domain_data"

_ROOT_OVERRIDE = "DATAMIMIC_ROOT"
_DATA_OVERRIDE = "DATAMIMIC_DOMAIN_DATA"
_STRICT_MODE_DISABLED_VALUES = ("0", "false", "False")
_FALLBACK_DATASET = "US"

# Track which dataset codes we already logged fallback for, to avoid log spam.
# This is process-global state: in a long-lived worker the once-per-code
# suppression persists across runs.
_logged_dataset_fallbacks: set[str] = set()


_DATASET_SUFFIX = r"_(?P<cc>[A-Z]{2})\.[A-Za-z0-9._-]+$"


_shipped_codes_by_root: dict[Path, frozenset[str]] = {}


def _shipped_dataset_codes(root: Path) -> frozenset[str]:
    """Dataset codes carried by at least one dataset-suffixed file under ``root`` (read once per root)."""
    if root not in _shipped_codes_by_root:
        _shipped_codes_by_root[root] = frozenset(
            suffix.group("cc")
            for _directory, _subdirectories, names in os.walk(root)
            for name in names
            if (suffix := re.search(_DATASET_SUFFIX, name))
        )
    return _shipped_codes_by_root[root]


def is_strict_dataset_mode() -> bool:
    """Return True when strict dataset mode is enabled.

    In strict mode (env `DATAMIMIC_STRICT_DATASET`), dataset fallbacks are
    disabled and missing dataset-suffixed files should surface as errors.
    """
    val = os.getenv("DATAMIMIC_STRICT_DATASET", "").strip()
    if not val:
        return False
    return val not in _STRICT_MODE_DISABLED_VALUES


def configured_dataset_overrides() -> tuple[str, ...]:
    """Report configured dataset roots without reading caller-controlled files."""
    return tuple(name for name in (_ROOT_OVERRIDE, _DATA_OVERRIDE) if os.getenv(name))


def repo_root(start: Path | None = None) -> Path:
    """Return repository root inferred from a file location.

    - Prefer `DATAMIMIC_ROOT` env var if provided.
    - Fallback: walk up until a directory containing `pyproject.toml` is found.
      If none found, use the third parent as previous behavior for compatibility.
    """
    env_root = os.getenv(_ROOT_OVERRIDE)
    if env_root:
        p = Path(env_root).expanduser().resolve()
        if p.exists():
            return p

    cur = (start or Path(__file__)).resolve()
    for ancestor in [cur, *cur.parents]:
        if (ancestor / "pyproject.toml").exists():
            return ancestor

    # Last resort: the conventional package depth. If even that is out of range the
    # file is not inside a recognisable project tree -> fail clearly instead of
    # silently returning the filesystem root.
    try:
        return cur.parents[3]
    except IndexError as e:
        raise RuntimeError(
            f"Cannot determine repository root from {cur} (no pyproject.toml found in any ancestor)"
        ) from e


def packaged_domain_data_root() -> Path:
    """Installed assets are distinct from caller-configured dataset overrides."""
    return Path(__file__).resolve().parents[2] / "shared" / DOMAIN_DATA_DIRNAME


def domain_data_root(start: Path | None = None) -> Path:
    """Return the absolute path to the `domain_data` directory.

    Resolution order (first match wins):
      1. `DATAMIMIC_DOMAIN_DATA` env var (absolute path)
      2. Walk up from `start` and return `<ancestor>/domain_data` if exists
      3. Packaged location: `domains/shared/domain_data` beside this package tree
      4. Default: `<repo>/domain_data`
    """
    env_data = os.getenv(_DATA_OVERRIDE)
    if env_data:
        p = Path(env_data).expanduser().resolve()
        return p

    cur = (start or Path(__file__)).resolve()
    for ancestor in [cur, *cur.parents]:
        candidate = ancestor / DOMAIN_DATA_DIRNAME
        if candidate.exists():
            return candidate

    root = repo_root(start)
    packaged_in_root = root / "datamimic_ce" / "domains" / "shared" / DOMAIN_DATA_DIRNAME
    if packaged_in_root.exists():
        return packaged_in_root

    package_root = Path(__file__).resolve().parents[3]
    if (start is None or cur.is_relative_to(package_root)) and (packaged_domain_data_root()).exists():
        return packaged_domain_data_root()

    return root / DOMAIN_DATA_DIRNAME


def dataset_path(*relative: str | os.PathLike[str], start: Path | None = None) -> Path:
    """Build a path under `domain_data` in a unified way.

    Example:
        dataset_path("healthcare", "medical", f"devices_{dataset}.csv")
    """
    root = domain_data_root(start)
    parts = list(map(str, relative))
    path = root.joinpath(*parts)

    # Smart fallback: if a dataset-suffixed file (e.g., name_CC.csv) is missing, fall back to _US
    #  Tests and runtime expect US as universal fallback when a specific dataset is not available.
    # Respect strict mode (DATAMIMIC_STRICT_DATASET) to disable this behavior for validation/testing.
    if parts:
        last = parts[-1]
        m = re.match(r"^(?P<stem>.+)_(?P<cc>[A-Z]{2})(?P<ext>\.[A-Za-z0-9._-]+)$", last)
        if m and not path.exists() and not is_strict_dataset_mode():
            cc = m.group("cc").upper()
            if cc != _FALLBACK_DATASET:
                fallback_name = f"{m.group('stem')}_{_FALLBACK_DATASET}{m.group('ext')}"
                fallback_path = root.joinpath(*parts[:-1], fallback_name)
                if fallback_path.exists():
                    # A code no shipped file carries is a typo or an unsupported dataset: labelling
                    # US rows with it would be silent wrong data. A shipped code that only lacks
                    # this one file keeps the documented US fallback.
                    if cc not in _shipped_dataset_codes(root):
                        raise invalid_dataset_error(dataset=cc)
                    # Log once per dataset code to avoid flooding logs
                    if cc not in _logged_dataset_fallbacks:
                        logger.warning(
                            "Dataset '%s' file '%s' not found; falling back to US dataset.",
                            cc,
                            last,
                        )
                        _logged_dataset_fallbacks.add(cc)
                    return fallback_path

    return path
