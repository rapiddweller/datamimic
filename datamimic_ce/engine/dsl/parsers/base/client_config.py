"""Credential attribute merging for database and MongoDB descriptor parsers."""

import logging
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import Literal, TypeAlias

from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import ATTR_ENVIRONMENT, ATTR_ID, ATTR_SYSTEM
from datamimic_ce.errors import IssueCode, client_config_error

logger = logging.getLogger("DATAMIMIC")

ConnectionProfileLoader: TypeAlias = Callable[[Path, str], dict[str, str]]
_DEFAULT_PROFILES = {"development": "local", "production": "environment"}


class ProfileSystem(StrEnum):
    DATABASE = "db"
    MONGODB = "mongo"
    KAFKA = "kafka"
    DWH = "dwh"
    OBJECT_STORAGE = "object-storage"


def fulfill_credentials(
    descriptor_dir: Path,
    descriptor_attr: dict[str, str],
    env_props: dict[str, str] | dict[str, object] | None,
    system_type: str,
    runtime_environment: Literal["development", "production"],
    profile_loader: ConnectionProfileLoader,
) -> dict[str, object]:
    environment = descriptor_attr.get(ATTR_ENVIRONMENT) or _DEFAULT_PROFILES.get(runtime_environment, "environment")
    system = descriptor_attr.get(ATTR_SYSTEM)

    if system is None:
        if system_type in tuple(ProfileSystem):
            system = descriptor_attr.get(ATTR_ID)
        else:
            raise client_config_error(code=IssueCode.CLIENT_SYSTEM_TYPE_UNSUPPORTED, system_type=system_type)

    conf_props = env_props if env_props else {}
    if environment and system:
        conf_props.update(profile_loader(descriptor_dir, environment))

    credentials: dict[str, object] = dict(descriptor_attr)
    for attr_key, attr_value in conf_props.items():
        if attr_key.startswith(f"{system}.{system_type}.") and attr_value is not None:
            attr_name = "".join(attr_key.split(".")[2:])
            credentials[attr_name] = attr_value

            if any(pattern in attr_name.lower() for pattern in ["password", "pwd", "pass"]):
                logger.debug(f"Get value for {attr_name}: ******")
            else:
                logger.debug(f"Get value for {attr_name}: {attr_value}")

    return credentials
