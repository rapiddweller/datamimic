# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from datamimic_ce.engine.io.api import Memstore, create_memstore


class MemstoreManager:
    """
    Manage all current mem-stores
    """

    def __init__(self) -> None:
        self._memstores: dict[str, Memstore] = {}

    def add_memstore(self, memstore_id: str) -> Memstore:
        """Register a new store and return its handle for the script namespace."""
        if memstore_id in self._memstores:
            raise ValueError(f"Memstore {memstore_id} has already existed")
        store = create_memstore()
        self._memstores[memstore_id] = store
        return store

    def get_memstore(self, memstore_id: str) -> Memstore:
        """
        Get memstore from pool using memstore_id
        :param memstore_id:
        :return:
        """
        if memstore_id not in self._memstores:
            raise ValueError(f"Cannot find memstore {memstore_id}")
        else:
            return self._memstores[memstore_id]

    def find_memstore(self, memstore_id: str) -> Memstore | None:
        return self._memstores.get(memstore_id)

    def contain(self, memstore_id: str) -> bool:
        """
        Check if specific memstore is existed in pool
        :param memstore_id:
        :return:
        """
        return memstore_id in self._memstores

    def get_memstores_list(self) -> list[str]:
        """
        Get all memstores in pool
        :return:
        """
        return list(self._memstores.keys())
