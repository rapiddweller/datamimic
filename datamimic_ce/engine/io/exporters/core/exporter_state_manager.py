# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com


class ExporterStateManager:
    """
    Manages the state of exporters for each worker.
    """

    def __init__(self, worker_id):
        self._worker_id = worker_id
        self._storage_dict = {}

    @property
    def worker_id(self):
        return self._worker_id

    def get_storage(self, key: str):
        if key not in self._storage_dict:
            self._storage_dict[key] = ExporterStateStorage()
        return self._storage_dict[key]


class ExporterStateStorage:
    """
    Stores the state of an exporter for a worker.
    """

    def __init__(self):
        self._global_counter = 0
        self._current_counter = 0
        self._chunk_index = 0

    @property
    def global_counter(self):
        return self._global_counter

    @property
    def current_counter(self):
        return self._current_counter

    @property
    def chunk_index(self):
        return self._chunk_index

    def rotate_chunk(self):
        self._chunk_index += 1
        self._current_counter = 0

    def save_state(self, global_counter: int, current_counter: int):
        self._global_counter = global_counter
        self._current_counter = current_counter
