# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from abc import ABC
from pathlib import Path

from datamimic_ce.engine.dsl.model.flow.branches.else_if_model import ElseIfModel
from datamimic_ce.engine.dsl.model.flow.branches.if_model import IfModel
from datamimic_ce.engine.dsl.parsers.base.client_config import ConnectionProfileLoader
from datamimic_ce.engine.dsl.parsers.base.statement_parser import StatementParser
from datamimic_ce.engine.dsl.parsers.input.xml import XmlElement
from datamimic_ce.engine.dsl.statements.base.statement import Statement
from datamimic_ce.engine.dsl.statements.flow.branches.condition_statement import ConditionStatement
from datamimic_ce.engine.dsl.statements.flow.branches.else_if_statement import ElseIfStatement
from datamimic_ce.engine.dsl.statements.flow.branches.else_statement import ElseStatement
from datamimic_ce.engine.dsl.statements.flow.branches.if_statement import IfStatement
from datamimic_ce.engine.dsl.vocabulary.constants import element_constants as elements


class IfElseBaseParser(StatementParser, ABC):
    def __init__(
        self,
        element: XmlElement,
        properties: dict,
        valid_element_tag: str,
    ):
        super().__init__(
            element,
            properties,
            valid_element_tag=valid_element_tag,
        )

    def parse(
        self,
        descriptor_dir: Path,
        parent_stmt: ConditionStatement,
        *,
        profile_loader: ConnectionProfileLoader,
    ) -> IfStatement | ElseIfStatement | ElseStatement:
        from datamimic_ce.engine.dsl.parsers.base.dispatch import (
            get_element_tag_by_statement,
            get_valid_sub_elements_set_by_tag,
            parse_sub_elements,
        )

        # Retrieve the root composite statement
        composite_stmt: Statement | None = parent_stmt
        while isinstance(composite_stmt, ConditionStatement | IfStatement):
            composite_stmt = composite_stmt.parent_stmt
        if composite_stmt is None:
            raise ValueError("conditional statement has no enclosing composite")
        # Get valid sub elements of the composite statement
        valid_sub_ele_set = get_valid_sub_elements_set_by_tag(get_element_tag_by_statement(composite_stmt))
        # Validate sub elements
        self.set_and_validate_valid_sub_elements(valid_sub_ele_set)

        parsed_stmt: IfStatement | ElseIfStatement | ElseStatement
        match self._valid_element_tag:
            case elements.EL_IF:
                parsed_stmt = IfStatement(self.validate_attributes(IfModel), parent_stmt)
            case elements.EL_ELSE_IF:
                parsed_stmt = ElseIfStatement(self.validate_attributes(ElseIfModel), parent_stmt)
            case elements.EL_ELSE:
                parsed_stmt = ElseStatement(parent_stmt)
            case _:
                raise ValueError(f"Invalid element tag for IfElseBaseParser: {self._valid_element_tag}")

        parse_sub_elements(
            descriptor_dir=descriptor_dir,
            element=self._element,
            properties=self._properties,
            parent_stmt=parsed_stmt,
            profile_loader=profile_loader,
        )
        return parsed_stmt
