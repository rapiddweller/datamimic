# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""
Educational institution entity model.

This module provides the EducationalInstitution entity model for generating
realistic educational institution data.
"""

from pathlib import Path

from datamimic_ce.domains.domain_core import BaseEntity
from datamimic_ce.domains.domain_core.labels import first_named_member
from datamimic_ce.domains.domain_core.property_cache import property_cache
from datamimic_ce.domains.public_sector.generators.educational_institution_generator import (
    EducationalInstitutionGenerator,
    InstitutionKind,
    InstitutionTrait,
)
from datamimic_ce.domains.shared.models.address import Address


class EducationalInstitution(BaseEntity):
    """Generate educational institution data.

    This class generates realistic educational institution data including
    school IDs, names, types, levels, addresses, contact information,
    staff counts, student counts, programs, and accreditations.

    It uses AddressEntity for generating address information.

    Data is loaded from country-specific CSV files when available,
    falling back to generic data files if needed.
    """

    def __init__(self, educational_institution_generator: EducationalInstitutionGenerator):
        super().__init__()
        self._educational_institution_generator = educational_institution_generator

    @property
    def dataset(self) -> str:
        """Expose dataset from generator."""
        return self._educational_institution_generator.dataset  #  reuse normalized dataset for CSV lookups

    # Property getters
    @property
    @property_cache
    def institution_id(self) -> str:
        """Get the institution ID.

        Unique per entity type and field within one service instance or descriptor run,
        including includes. Direct construction, separate runs and existing target data
        are outside this guarantee.

        Returns:
            A unique identifier for the institution.
        """
        candidate = self._educational_institution_generator.generate_institution_id_candidate()
        return self._claim_identifier("institution_id", candidate)

    @property
    @property_cache
    def name(self) -> str:
        """Get the institution name.

        Returns:
            The institution name.
        """
        city = self.address.city
        state = self.address.state
        institution_type = self.type
        level = self.level
        return self._educational_institution_generator.generate_name(city, state, institution_type, level)

    @property
    @property_cache
    def type(self) -> str:
        """Get the institution type.

        Returns:
            The institution type.
        """
        #  move dataset I/O and weighted selection into generator helper
        return self._educational_institution_generator.pick_institution_type(start=Path(__file__))

    @property
    @property_cache
    def level(self) -> str:
        """Get the education level.

        Returns:
            The education level.
        """
        institution_type = self.type
        # Delegate to generator for consistent anti-repetition and dataset handling
        return self._educational_institution_generator.pick_level(institution_type, start=Path(__file__))

    @property
    @property_cache
    def founding_year(self) -> int:
        """Get the founding year.

        Returns:
            The founding year.
        """
        current_year = self._educational_institution_generator.reference_now.year
        min_age = 5  # Minimum age for a school
        max_age = 200  # Maximum age for a school (oldest universities)

        # Adjust based on institution type - universities tend to be older
        kind = first_named_member(self.type, InstitutionKind)
        if kind is InstitutionKind.UNIVERSITY:
            min_age = 20
            max_age = 300
        elif kind is InstitutionKind.COLLEGE:
            min_age = 15
            max_age = 150

        return current_year - self._educational_institution_generator.rng.randint(min_age, max_age)

    @property
    @property_cache
    def student_count(self) -> int:
        """Get the student count.

        Returns:
            The number of students.
        """
        institution_type = self.type
        level = self.level
        return self._educational_institution_generator.generate_student_count(institution_type, level)

    @property
    @property_cache
    def staff_count(self) -> int:
        """Get the staff count.

        Returns:
            The number of staff members.
        """
        student_count = self.student_count
        return self._educational_institution_generator.generate_staff_count(student_count)

    @property
    @property_cache
    def website(self) -> str:
        """Get the institution website.

        Returns:
            The institution website URL.
        """
        # Derive from name
        name = self.name.lower()

        # Simplified name for URL
        url_name = name.replace(" ", "")
        url_name = "".join(c for c in url_name if c.isalnum())

        # Determine domain extension based on type
        kind = first_named_member(self.type, InstitutionKind)
        if kind is InstitutionKind.UNIVERSITY or kind is InstitutionKind.COLLEGE:
            domain = ".edu"
        elif (
            kind is InstitutionKind.SCHOOL
            and first_named_member(self.type, InstitutionTrait) is InstitutionTrait.PUBLIC
        ):
            domain = ".k12.us"
        else:
            domain = ".org"

        return f"https://www.{url_name}{domain}"

    @property
    @property_cache
    def email(self) -> str:
        """Get the institution email address.

        Returns:
            The institution email address.
        """

        # Extract domain from website
        website = self.website
        domain = website.replace("https://www.", "")

        return f"info@{domain}"

    @property
    @property_cache
    def phone(self) -> str:
        """Get the institution phone number.

        Returns:
            The institution phone number.
        """
        return self._educational_institution_generator.phone_number_generator.generate()

    @property
    @property_cache
    def programs(self) -> list[str]:
        """Get the educational programs offered.

        Returns:
            A list of programs.
        """
        level = self.level
        return self._educational_institution_generator.generate_programs(level, start=Path(__file__))

    @property
    @property_cache
    def accreditations(self) -> list[str]:
        """Get the institution accreditations.

        Returns:
            A list of accreditations.
        """
        institution_type = self.type
        return self._educational_institution_generator.pick_accreditations(institution_type, start=Path(__file__))

    @property
    @property_cache
    def facilities(self) -> list[str]:
        """Get the institution facilities.

        Returns:
            A list of facilities.
        """
        institution_type = self.type
        return self._educational_institution_generator.pick_facilities(institution_type, start=Path(__file__))

    @property
    @property_cache
    def address(self) -> Address:
        """Get the institution address.

        Returns:
            A dictionary containing the institution's address information.
        """
        return Address(self._educational_institution_generator.address_generator)

    def to_dict(self) -> dict[str, object]:
        """Convert the educational institution entity to a dictionary.

        Returns:
            A dictionary containing all educational institution properties.
        """
        return {
            "institution_id": self.institution_id,
            "name": self.name,
            "type": self.type,
            "level": self.level,
            "founding_year": self.founding_year,
            "student_count": self.student_count,
            "staff_count": self.staff_count,
            "website": self.website,
            "email": self.email,
            "phone": self.phone,
            "programs": self.programs,
            "accreditations": self.accreditations,
            "facilities": self.facilities,
            "address": self.address.to_dict(),
        }
