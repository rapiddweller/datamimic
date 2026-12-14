# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com
import logging
import time
import uuid
from pathlib import Path

from datamimic_ce.engine.runtime.api import create_run_session
from datamimic_ce.engine.runtime.contracts import FactoryConfig, RunRequest

logger = logging.getLogger("DATAMIMIC")


class DataMimicTestFactory:
    def __init__(self, xml_path: Path | str, entity_name: str) -> None:
        self._xml_path = Path(xml_path)
        self._entity_name = entity_name

    def create(self, custom_data: dict[str, object] | None = None) -> object:
        """Return the native row. Overrides require a dictionary row."""
        return self._generate(1, custom_data)[0]

    def create_batch(self, count: int, custom_data: dict[str, object] | None = None) -> list[object]:
        """Return the captured rows in order. Overrides require dictionary rows."""
        return self._generate(count, custom_data)

    def _generate(self, count: int, custom_data: dict[str, object] | None) -> list[object]:
        factory_config = FactoryConfig(self._entity_name, count=count, custom_data=custom_data)

        test_engine = create_run_session(
            RunRequest(
                descriptor_path=self._xml_path,
                task_id=str(uuid.uuid4()),
                test_mode=True,
                factory_config=factory_config,
            )
        )

        start_time = time.perf_counter()
        test_engine.execute()
        logger.info(f"The test took {time.perf_counter() - start_time} seconds to execute.")

        capture = test_engine.capture_test_result()
        result = capture.get(self._entity_name) if capture is not None else None
        # The public capture checks must also run under python -O.
        if result is None or len(result) != count:
            raise AssertionError

        if custom_data is not None:
            for entity in result:
                if not isinstance(entity, dict):
                    raise TypeError("Factory custom_data requires dictionary rows")
                entity.update(custom_data)

        return result
