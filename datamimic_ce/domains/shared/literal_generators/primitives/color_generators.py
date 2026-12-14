# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

import random

from datamimic_ce.domains.domain_core.base_literal_generator import BaseLiteralGenerator

_RGB = "rgb"
_NAME = "name"


class ColorGenerator(BaseLiteralGenerator):
    """Generate color values in different formats."""

    def __init__(self, format_type: str = "hex", rng: random.Random | None = None):
        """
        Initialize ColorGenerator.

        Args:
            format_type (str): The color format to generate. Options: 'hex', 'rgb', 'name'
        """
        super().__init__(rng=rng)
        self._format = format_type.lower()
        self._color_names = [
            "red",
            "green",
            "blue",
            "yellow",
            "purple",
            "orange",
            "black",
            "white",
            "brown",
            "gray",
            "pink",
            "cyan",
            "magenta",
            "silver",
            "gold",
            "navy",
            "olive",
            "maroon",
            "lime",
            "teal",
            "indigo",
            "violet",
            "coral",
            "crimson",
        ]

    def generate(self) -> str:
        """Generate a color value.

        Returns:
            str: Generated color in specified format
        """
        if self._format == _RGB:
            # Generate random RGB values
            r = self._rng.randint(0, 255)
            g = self._rng.randint(0, 255)
            b = self._rng.randint(0, 255)
            return f"rgb({r},{g},{b})"
        elif self._format == _NAME:
            return self._rng.choice(self._color_names)
        else:  # hex format
            # Generate hex color manually
            r = self._rng.randint(0, 255)
            g = self._rng.randint(0, 255)
            b = self._rng.randint(0, 255)
            return f"#{r:02x}{g:02x}{b:02x}"
