# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from datamimic_ce.domains.api import CustomConverter


class Decorate(CustomConverter):
    def convert(self, value):
        return f"[{value}]" if self._ctx is not None else value
