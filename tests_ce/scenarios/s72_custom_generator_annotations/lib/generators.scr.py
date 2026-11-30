# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

# The setup execution namespace supplies Generator; Text is an author-defined alias.
Text = str


class DirectTextGenerator(Generator):
    def __init__(self, min: "str | None" = None, max: int = 0):
        self.label = min
        self.amount = max

    def generate(self):
        return f"{self.label}:{self.amount}"


class AliasedTextGenerator(Generator):
    def __init__(self, min: "Text | None" = None, max: int = 0):
        self.label = min
        self.amount = max

    def generate(self):
        return f"{self.label}:{self.amount}"
