# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

import copy
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ValidationError

from datamimic_ce.engine.dsl.parsers.base.dispatch import (
    get_valid_sub_elements_set_by_tag,
    retrieve_element_attributes,
)
from datamimic_ce.engine.dsl.parsers.input.xml import XmlElement, xml_tag
from datamimic_ce.engine.dsl.statements.base.composite_statement import CompositeStatement
from datamimic_ce.engine.dsl.statements.base.statement import Statement
from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import ATTR_ID, ATTR_NAME
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import EL_COMMENT, EL_DATABASE, EL_MONGODB
from datamimic_ce.errors import DescriptorLocation, IssueCode, parser_validation_error


class StatementParser(ABC):
    """
    Super class of all element parser
    """

    # Define a type variable T, which is a subclass of BaseModel
    BaseModelRelativeClass = TypeVar("BaseModelRelativeClass", bound=BaseModel)

    def __init__(
        self,
        element: XmlElement,
        env_properties: dict[str, str] | dict[str, object] | None,
        valid_element_tag: str,
    ):
        self._element: XmlElement = element
        self._properties = env_properties
        self._runtime_environment: Literal["development", "production"] = "production"
        self._valid_element_tag = valid_element_tag
        self._valid_sub_elements = get_valid_sub_elements_set_by_tag(valid_element_tag)

        # Validate XML element
        self._validate_element_tag()
        self._validate_sub_elements()
        self._validate_statement_name()

    @property
    def properties(self) -> dict[str, str] | dict[str, object] | None:
        return self._properties

    @property
    def runtime_environment(self) -> Literal["development", "production"]:
        return self._runtime_environment

    def set_runtime_environment(self, value: Literal["development", "production"]) -> None:
        self._runtime_environment = value

    @abstractmethod
    def parse(self, *args, **kwargs: Any) -> Statement:
        """
        Parse Element to Statement
        :return:
        """

    def _validate_statement_name(self) -> None:
        """
        Validate statement name
        :return:
        """
        generator_class_name_list = [
            "CNPJGenerator",
            "CPFGenerator",
            "IncrementGenerator",
            "DateTimeGenerator",
            "DepartmentNameGenerator",
            "BirthdateGenerator",
            "EmailAddressGenerator",
            "DomainGenerator",
            "EANGenerator",
            "SectorGenerator",
            "UUIDGenerator",
            "BooleanGenerator",
            "PhoneNumberGenerator",
            "IntegerGenerator",
            "StringGenerator",
            "FloatGenerator",
            "SSNGenerator",
            "DataFakerGenerator",
            "AcademicTitleGenerator",
            "CompanyNameGenerator",
            "FamilyNameGenerator",
            "GenderGenerator",
            "GivenNameGenerator",
            "StreetNameGenerator",
            "UrlGenerator",
            "SequenceTableGenerator",
            "NobilityTitleGenerator",
        ]
        reserved_name_list = generator_class_name_list
        ele_name = self._element.get(ATTR_NAME, None)
        if ele_name in reserved_name_list:
            raise parser_validation_error(
                code=IssueCode.PARSER_RESERVED_NAME,
                element_tag=xml_tag(self._element),
                name=ele_name,
                location=DescriptorLocation(xml_tag(self._element), attribute=ATTR_NAME),
            )

    def _validate_element_tag(self) -> None:
        """
        Validate element tag
        :return:
        """
        tag = xml_tag(self._element)
        if tag != self._valid_element_tag:
            raise parser_validation_error(
                code=IssueCode.PARSER_INVALID_TAG,
                expected=self._valid_element_tag,
                actual=tag,
                location=DescriptorLocation(tag),
            )

    def set_and_validate_valid_sub_elements(self, valid_sub_ele_set: set | None) -> None:
        """
        Set and validate valid sub elements
        :return:
        """
        self._valid_sub_elements = valid_sub_ele_set
        self._validate_sub_elements()

    def _validate_sub_elements(self, composite_stmt: CompositeStatement | None = None) -> None:
        """
        Validate sub elements
        :return:
        """
        # Return if valid_sub_ele_set has not been set
        if self._valid_sub_elements is None:
            return
        # <comment> is an ignored documentation element accepted in any context.
        non_comment_children = [child for child in self._element if xml_tag(child) != EL_COMMENT]
        if len(self._valid_sub_elements) == 0 and len(non_comment_children) > 0:
            raise parser_validation_error(
                code=IssueCode.PARSER_NO_SUBELEMENTS_ALLOWED,
                element_tag=xml_tag(self._element),
                parent_clause=f" inside element '{composite_stmt.name}'" if composite_stmt is not None else "",
                location=DescriptorLocation(xml_tag(self._element)),
            )
        for child in non_comment_children:
            if xml_tag(child) not in self._valid_sub_elements:
                raise parser_validation_error(
                    code=IssueCode.PARSER_INVALID_CHILD,
                    element_tag=xml_tag(self._element),
                    child_tag=xml_tag(child),
                    expected=", ".join(f"<{tag}>" for tag in sorted(self._valid_sub_elements)),
                    location=DescriptorLocation(xml_tag(self._element)),
                )

    def validate_attributes(
        self,
        model: type[BaseModelRelativeClass],
        fulfilled_credentials: dict[str, object] | None = None,
        *,
        check_attributes: Callable[[dict[str, object]], None] | None = None,
    ) -> BaseModelRelativeClass:
        """
        Validate XML model attributes
        :return:
        """
        original_attributes: dict[str, object] = {}
        if fulfilled_credentials:
            original_attributes.update(fulfilled_credentials)
        else:
            original_attributes.update(copy.deepcopy(self._element.attrib))
        # Retrieve config value from properties files
        attributes = retrieve_element_attributes(original_attributes, self._properties)
        if check_attributes is not None:
            check_attributes(attributes)
        try:
            return model(**attributes)
        except ValidationError as err:
            if xml_tag(self._element) in [
                EL_MONGODB,
                EL_DATABASE,
            ]:
                msg_err = (
                    f"Failed while parsing <{xml_tag(self._element)}> "
                    f"'{self._element.get(ATTR_NAME) or self._element.get(ATTR_ID)}' configuration. "
                    f"Please make sure all required attributes "
                    f"are provided in either XML or environment settings:"
                )
            else:
                msg_err = (
                    f"Failed while parsing attributes of element <{xml_tag(self._element)}> "
                    f"naming '{self._element.get(ATTR_NAME) or self._element.get(ATTR_ID)}':"
                )
            details = err.errors(include_input=False, include_context=False)
            for err_detail in details:
                loc_list = err_detail.get("loc")
                loc = ".".join(map(str, loc_list)) if loc_list else None
                msg = err_detail.get("msg")
                new_msg = f"\n - {msg}" if loc in (None, "__root__") else f"\n - {loc}: {msg}"
                msg_err = msg_err + new_msg
            validation_errors: tuple[dict[str, object], ...] = tuple(
                {"loc": tuple(detail["loc"]), "type": detail["type"], "msg": detail["msg"]} for detail in details
            )
            line = self._element.sourceline if isinstance(self._element, XmlElement) else None
            raise parser_validation_error(
                code=IssueCode.PARSER_VALIDATION_FAILED,
                details=msg_err,
                validation_errors=validation_errors,
                location=DescriptorLocation(xml_tag(self._element), line=line),
            ) from err
