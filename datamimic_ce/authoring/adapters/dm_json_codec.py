# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.

"""The sole model-registry-backed codec between agent DM JSON and DATAMIMIC XML."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from copy import deepcopy

from lxml import etree
from pydantic import JsonValue, ValidationError

from datamimic_ce.authoring.domain.dm_json import (
    DM_JSON_TRAVERSAL_COUNT,
    DM_JSON_TRAVERSAL_LIMIT,
    DmJsonCodecError,
    DmJsonCompilation,
    DmJsonContentV1,
    DmJsonDocumentV1,
    DmJsonNodeV1,
    DmJsonScalar,
)
from datamimic_ce.engine.dsl.api import (
    ATTR_COUNT,
    ATTR_MAX_COUNT,
    ATTR_SOURCE,
    EL_GENERATE,
    EL_ID,
    ElementContentMode,
    ElementContentModeKind,
    ElementSchema,
    SchemaIndex,
    check_is_digit_or_script,
    element_vocabulary,
)
from datamimic_ce.engine.dsl.parsers.input import DTDForbiddenError, parse_xml_source

# An alias whose spelling carries meaning keeps its kind: an <id> is a primary-key column under createTable.
_KEPT_ALIASES = frozenset({EL_ID})
_JSON_NULL = "null"
_TRAVERSAL_XML = {DM_JSON_TRAVERSAL_COUNT: ATTR_COUNT, DM_JSON_TRAVERSAL_LIMIT: ATTR_MAX_COUNT}
_TRAVERSAL_JSON = {attribute: name for name, attribute in _TRAVERSAL_XML.items()}


def _document_kind(tag: str, vocabulary: SchemaIndex) -> str:
    """The DM JSON kind of an XML tag: its canonical tag, except for an alias that carries meaning."""
    return tag if tag in _KEPT_ALIASES else vocabulary.canonical_tag(tag)


class CeDmJsonCodec:
    """Own DM JSON representation, schema projection and XML round trips."""

    def compile(self, document: DmJsonDocumentV1) -> DmJsonCompilation:
        vocabulary = element_vocabulary()
        root = _compile_node(document.root, vocabulary, path=("root",))
        if document.root.comment is not None:
            root.addprevious(_xml_comment(document.root.comment, path=("root", "comment")))
        tree = root.getroottree()
        _indent_elements(root)
        serialized = etree.tostring(tree, encoding="unicode", pretty_print=True)
        if not isinstance(serialized, str):  # pragma: no cover - lxml contract
            raise TypeError("XML serializer did not return text")
        xml = serialized.strip()
        # Hash the values read back from XML, where every attribute is textual.
        return DmJsonCompilation(document=_decompile(xml, vocabulary), xml=xml)

    def decompile(self, xml: str) -> DmJsonDocumentV1:
        return _decompile(xml, element_vocabulary())

    def document_schema(self) -> dict[str, object]:
        return self.project_document_schema(DmJsonDocumentV1.model_json_schema())

    def project_document_schema(self, schema: Mapping[str, object]) -> dict[str, object]:
        return _project_dm_json_variants_into_schema(schema)


def _decompile(xml: str, vocabulary: SchemaIndex) -> DmJsonDocumentV1:
    try:
        tree = parse_xml_source(xml, preserve_comments=True, preserve_pis=True).getroottree()
    except DTDForbiddenError as error:
        raise DmJsonCodecError("DTD declarations are not supported", path=("xml",)) from error
    except (etree.XMLSyntaxError, UnicodeError) as error:
        raise DmJsonCodecError("Invalid XML syntax or encoding.", path=("xml",)) from error
    if tree.docinfo.doctype:
        raise DmJsonCodecError("DTD declarations are not supported", path=("xml",))
    root = tree.getroot()
    if not isinstance(root.tag, str):
        raise DmJsonCodecError("XML has no element root", path=("xml",))
    try:
        return DmJsonDocumentV1(root=_decompile_node(root, vocabulary, path=("root",), comment=_root_comment(root)))
    except (TypeError, ValueError, ValidationError) as error:
        if isinstance(error, DmJsonCodecError):
            raise
        raise DmJsonCodecError(
            "XML cannot be represented by the registered DM JSON contract.", path=("root",)
        ) from error


def _indent_elements(element: etree._Element, level: int = 0) -> None:
    # Preserve whitespace-only leaf bodies (echo), which etree.indent rewrites.
    if len(element):
        closing_indent = "\n" + "    " * level
        child_indent = closing_indent + "    "
        element.text = child_indent
        for child in element:
            _indent_elements(child, level + 1)
            child.tail = closing_indent if child.getnext() is None else child_indent


def is_source_driven_properties(tag: str, properties: Mapping[str, object]) -> bool:
    return tag == EL_GENERATE and ATTR_SOURCE in properties


def _property_name(
    definition: ElementSchema,
    spelling: str,
    *,
    from_xml: bool,
    source_driven: bool,
    path: tuple[str | int, ...],
) -> str:
    if not from_xml and spelling in _TRAVERSAL_XML:
        if not source_driven:
            raise DmJsonCodecError(
                f"{spelling} is valid only for a source-driven generate element", path=path + (spelling,)
            )
        return spelling
    name = definition.resolve_property(spelling)
    if name is None:
        message = (
            f"XML attribute {spelling!r} on {definition.canonical!r} is not representable in DM JSON"
            if from_xml
            else f"unsupported property {spelling!r} for element {definition.canonical!r}"
        )
        raise DmJsonCodecError(message, path=path + (spelling,))
    field = definition.properties.get(name)
    if field is None:
        raise DmJsonCodecError(
            f"element {definition.canonical!r} represents {name} through content, not properties", path=path
        )
    if not source_driven or field.name not in _TRAVERSAL_JSON:
        return name
    traversal = _TRAVERSAL_JSON[field.name]
    if not from_xml or spelling != field.name:
        raise DmJsonCodecError(f"source-driven generate uses {traversal!r}, not {spelling!r}", path=path + (spelling,))
    return traversal


def _normalize_properties(
    definition: ElementSchema,
    properties: Mapping[str, DmJsonScalar],
    *,
    from_xml: bool,
    path: tuple[str | int, ...],
) -> dict[str, DmJsonScalar]:
    source_driven = is_source_driven_properties(definition.canonical, properties)
    normalized: dict[str, DmJsonScalar] = {}
    for spelling, raw_value in properties.items():
        name = _property_name(definition, spelling, from_xml=from_xml, source_driven=source_driven, path=path)
        if name in normalized:
            raise DmJsonCodecError(f"duplicate property spelling for {name!r}", path=path + (spelling,))
        if source_driven and name in _TRAVERSAL_XML:
            normalized[name] = _traversal_value(definition, name, raw_value, from_xml=from_xml, path=path + (name,))
        else:
            normalized[name] = _normalize_property_value(
                definition.properties[name].normalize, raw_value, path=path + (name,)
            )
    order = {name: index for index, name in enumerate((*definition.properties, *_TRAVERSAL_XML))}
    return dict(sorted(normalized.items(), key=lambda item: order[item[0]]))


def _traversal_value(
    definition: ElementSchema, name: str, value: DmJsonScalar, *, from_xml: bool, path: tuple[str | int, ...]
) -> int | str:
    # XML spells numbers as text. DM JSON distinguishes numbers, expressions and booleans.
    if from_xml:
        if name == DM_JSON_TRAVERSAL_LIMIT:
            value = _normalize_property_value(definition.attributes[ATTR_MAX_COUNT].normalize, value, path=path)
        elif isinstance(value, str) and value.isdecimal():
            try:
                return int(value)
            except ValueError as error:
                raise DmJsonCodecError("Invalid source count.", path=path) from error
    if name == DM_JSON_TRAVERSAL_COUNT and isinstance(value, str) and not value.isdigit():
        try:
            return check_is_digit_or_script(value)
        except ValueError as error:
            raise DmJsonCodecError("Property must be a non-negative count or runtime expression.", path=path) from error
    if type(value) is float and value.is_integer():
        value = int(value)
    if name == DM_JSON_TRAVERSAL_LIMIT:
        if type(value) is not int or value < 1:
            raise DmJsonCodecError("traversal_limit must be a positive integer", path=path)
    elif type(value) is not int or value < 0:
        raise DmJsonCodecError("traversal_count must be a non-negative integer or runtime expression", path=path)
    return value


def _checked_attributes(
    definition: ElementSchema,
    properties: Mapping[str, DmJsonScalar],
    node: DmJsonNodeV1,
    vocabulary: SchemaIndex,
    *,
    path: tuple[str | int, ...],
) -> dict[str, str]:
    allowed_children = definition.canonical_children
    seen: set[str] = set()
    for index, child in enumerate(node.children):
        kind = _document_kind(child.kind, vocabulary)
        if allowed_children is not None and vocabulary.canonical_tag(kind) not in allowed_children:
            raise DmJsonCodecError(
                f"element {definition.canonical!r} does not allow child element {kind!r}",
                path=path + ("children", index, "kind"),
            )
        if kind in definition.singleton_children:
            if kind in seen:
                raise DmJsonCodecError(f"duplicate child container {kind!r}", path=path + ("children", index))
            seen.add(kind)

    attributes: dict[str, str] = {}
    for name, value in properties.items():
        field = definition.properties.get(name)
        attribute = field.name if field is not None else _TRAVERSAL_XML[name]
        attributes[attribute] = _xml_scalar(value)
    if node.content is not None:
        mode = next((item for item in definition.content_modes if item.kind is node.content.kind), None)
        if mode is None:
            allowed = ", ".join(sorted(item.kind.value for item in definition.content_modes)) or "none"
            raise DmJsonCodecError(
                f"element {definition.canonical!r} does not support content mode {node.content.kind.value!r}; "
                f"allowed: {allowed}",
                path=path + ("content",),
            )
        if mode.kind in {ElementContentModeKind.URI, ElementContentModeKind.SCRIPT}:
            if len(mode.required_attributes) != 1:
                raise DmJsonCodecError(
                    f"content mode {mode.kind.value!r} does not have one canonical attribute", path=path + ("content",)
                )
            attributes[mode.required_attributes[0]] = node.content.value
    try:
        definition.check(attributes)
    except ValueError as error:
        raise DmJsonCodecError(
            "Element properties violate registered DSL constraints.", path=path + ("properties",)
        ) from error
    return attributes


def _compile_node(node: DmJsonNodeV1, vocabulary: SchemaIndex, *, path: tuple[str | int, ...]) -> etree._Element:
    definition = vocabulary.get(node.kind)
    if definition is None:
        raise DmJsonCodecError(f"unknown DATAMIMIC element kind {node.kind!r}", path=path + ("kind",))
    properties = _normalize_properties(definition, node.properties, from_xml=False, path=path + ("properties",))
    element = etree.Element(_document_kind(node.kind, vocabulary))
    for index, child in enumerate(node.children):
        if child.comment is not None:
            element.append(_xml_comment(child.comment, path=path + ("children", index, "comment")))
        element.append(_compile_node(child, vocabulary, path=path + ("children", index)))
    attributes = _checked_attributes(definition, properties, node, vocabulary, path=path)
    for attribute, value in attributes.items():
        try:
            element.set(attribute, value)
        except ValueError as error:
            name = definition.resolve_property(attribute)
            location: tuple[str | int, ...]
            if name is not None and name in properties:
                location = ("properties", name)
            elif attribute in _TRAVERSAL_JSON:
                location = ("properties", _TRAVERSAL_JSON[attribute])
            else:
                location = ("content", "value")
            raise DmJsonCodecError("property contains invalid XML characters", path=path + location) from error
    if node.content is not None and node.content.kind in {ElementContentModeKind.TEXT, ElementContentModeKind.INLINE}:
        try:
            element.text = node.content.value
        except ValueError as error:
            raise DmJsonCodecError(
                "content contains invalid XML characters", path=path + ("content", "value")
            ) from error
    return element


def _decompile_node(
    element: etree._Element,
    vocabulary: SchemaIndex,
    *,
    path: tuple[str | int, ...],
    comment: str | None = None,
) -> DmJsonNodeV1:
    if not isinstance(element.tag, str) or element.tag.startswith("{") or ":" in element.tag:
        raise DmJsonCodecError("namespaced XML elements are not representable in DM JSON", path=path + ("kind",))
    definition = vocabulary.get(element.tag)
    if definition is None:
        raise DmJsonCodecError(f"unsupported XML element {element.tag!r}", path=path + ("kind",))
    if element.nsmap:
        raise DmJsonCodecError("XML namespace declarations are not representable", path=path)
    raw_attributes = dict(element.attrib)
    content = _decompile_content(definition.content_modes, raw_attributes, element.text, path=path)
    properties = _normalize_properties(definition, raw_attributes, from_xml=True, path=path + ("properties",))
    if any(child.tail and child.tail.strip() for child in element):
        raise DmJsonCodecError("mixed XML child/tail content is not representable", path=path)
    children = _decompile_children(element, vocabulary, path=path)
    node = DmJsonNodeV1(
        kind=_document_kind(element.tag, vocabulary),
        properties=properties,
        content=content,
        comment=comment,
        children=children,
    )
    _checked_attributes(definition, properties, node, vocabulary, path=path)
    return node


def _decompile_children(
    element: etree._Element, vocabulary: SchemaIndex, *, path: tuple[str | int, ...]
) -> tuple[DmJsonNodeV1, ...]:
    """Associate every XML comment before a node with that node, in document order."""

    children: list[DmJsonNodeV1] = []
    pending_comments: list[str] = []
    for raw_child in element:
        if isinstance(raw_child, etree._Comment):
            pending_comments.append(_comment_text(raw_child, path=path + ("children", len(children), "comment")))
            continue
        if not isinstance(raw_child.tag, str):
            raise DmJsonCodecError("unsupported XML node is not representable in DM JSON", path=path)
        children.append(
            _decompile_node(
                raw_child,
                vocabulary,
                path=path + ("children", len(children)),
                comment=_join_comments(pending_comments),
            )
        )
        pending_comments.clear()
    if pending_comments:
        raise DmJsonCodecError(
            "XML comment must precede a descriptor node; add a descriptor element after the comment "
            "or remove the comment",
            path=path + ("children",),
            remediation="Add a descriptor element after the comment, or remove the comment.",
        )
    return tuple(children)


def _join_comments(comments: list[str]) -> str | None:
    """Keep consecutive comments as one deterministic DM JSON comment string."""
    return " | ".join(comments) if comments else None


def _root_comment(root: etree._Element) -> str | None:
    if root.getnext() is not None:
        raise DmJsonCodecError("XML comment must precede the descriptor root", path=("root", "comment"))
    comments: list[etree._Comment] = []
    sibling = root.getprevious()
    while sibling is not None:
        if not isinstance(sibling, etree._Comment):
            raise DmJsonCodecError("unsupported XML node before descriptor root", path=("xml",))
        comments.append(sibling)
        sibling = sibling.getprevious()
    return _join_comments([_comment_text(comment, path=("root", "comment")) for comment in reversed(comments)])


def _comment_text(comment: etree._Comment, *, path: tuple[str | int, ...]) -> str:
    if not isinstance(comment.text, str):
        raise DmJsonCodecError("invalid XML comment: comment text must not be blank", path=path)
    try:
        normalized = DmJsonNodeV1(kind="comment-holder", comment=comment.text).comment
    except ValidationError as error:
        raise DmJsonCodecError("Invalid XML comment.", path=path) from error
    if normalized is None:  # pragma: no cover - guarded by the explicit input check above
        raise DmJsonCodecError("invalid XML comment: comment text must not be blank", path=path)
    return normalized


def _xml_comment(value: str, *, path: tuple[str | int, ...]) -> etree._Comment:
    try:
        return etree.Comment(value)
    except ValueError as error:
        raise DmJsonCodecError("Invalid XML comment.", path=path) from error


def _decompile_content(
    modes: tuple[ElementContentMode, ...],
    attributes: dict[str, str],
    text: str | None,
    *,
    path: tuple[str | int, ...],
) -> DmJsonContentV1 | None:
    attribute_modes = tuple(
        mode
        for mode in modes
        if mode.kind in {ElementContentModeKind.URI, ElementContentModeKind.SCRIPT}
        and mode.required_attributes
        and all(attribute in attributes for attribute in mode.required_attributes)
    )
    body_modes = tuple(
        mode for mode in modes if mode.kind in {ElementContentModeKind.TEXT, ElementContentModeKind.INLINE}
    )
    body = text if text and (body_modes or text.strip()) else None
    if len(attribute_modes) + (1 if body is not None else 0) > 1:
        raise DmJsonCodecError("multiple XML content modes are not representable", path=path + ("content",))
    if attribute_modes:
        mode = attribute_modes[0]
        if len(mode.required_attributes) != 1:
            raise DmJsonCodecError("multi-attribute content modes are unsupported", path=path + ("content",))
        return DmJsonContentV1(kind=mode.kind, value=attributes.pop(mode.required_attributes[0]))
    if body is not None:
        if len(body_modes) != 1:
            raise DmJsonCodecError("XML body has no unambiguous registered content mode", path=path + ("content",))
        return DmJsonContentV1(kind=body_modes[0].kind, value=body)
    return None


def _normalize_property_value(
    normalize: Callable[[JsonValue], JsonValue],
    value: JsonValue,
    *,
    path: tuple[str | int, ...],
) -> DmJsonScalar:
    try:
        normalized = normalize(value)
    except ValidationError as direct_error:
        if type(value) not in {int, float, bool}:
            raise _property_validation_error(direct_error, path) from direct_error
        try:
            normalized = normalize(str(value))
        except ValidationError as string_error:
            raise _property_validation_error(direct_error, path) from string_error
    if isinstance(normalized, bool | str | int | float):
        return normalized
    raise DmJsonCodecError("XML-backed properties must normalize to JSON scalars", path=path)


def _property_validation_error(error: ValidationError, path: tuple[str | int, ...]) -> DmJsonCodecError:
    validation_types: list[JsonValue] = [
        kind
        for kind in sorted(
            {detail["type"] for detail in error.errors(include_input=False, include_context=False, include_url=False)}
        )
    ]
    return DmJsonCodecError(
        "Property failed registered DSL validation.",
        path=path,
        expected={"validation_error_types": validation_types},
    )


def _xml_scalar(value: object) -> str:
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) in {str, int, float}:
        return str(value)
    raise TypeError(f"unsupported XML scalar {type(value).__name__}")


def _enum_member_name(tag: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", tag).strip("_").upper() or "ELEMENT"


def _project_dm_json_variants_into_schema(schema: Mapping[str, object]) -> dict[str, object]:
    projected = deepcopy(dict(schema))
    raw_definitions = projected.get("$defs")
    if not isinstance(raw_definitions, dict) or DmJsonNodeV1.__name__ not in raw_definitions:
        return projected
    vocabulary = element_vocabulary()
    tags = tuple(dict.fromkeys(_document_kind(tag, vocabulary) for tag in vocabulary.tags))
    mapping: dict[str, str] = {}
    for tag in tags:
        definition_name = f"DmJsonNode_{_enum_member_name(tag)}"
        mapping[tag] = f"#/$defs/{definition_name}"
        raw_definitions[definition_name] = _node_variant_schema(tag, vocabulary)
    raw_definitions[DmJsonNodeV1.__name__] = {
        "discriminator": {"propertyName": "kind", "mapping": mapping},
        "oneOf": [{"$ref": reference} for reference in mapping.values()],
        "title": DmJsonNodeV1.__name__,
    }

    def restrict_root(value: object) -> None:
        if isinstance(value, dict):
            if value.get("title") == DmJsonDocumentV1.__name__:
                properties = value.get("properties")
                if isinstance(properties, dict):
                    properties["root"] = {"$ref": "#/$defs/DmJsonNode_SETUP"}
            for child in value.values():
                restrict_root(child)
        elif isinstance(value, list):
            for child in value:
                restrict_root(child)

    restrict_root(projected)
    return projected


def _node_variant_schema(tag: str, vocabulary: SchemaIndex) -> dict[str, object]:
    definition = vocabulary.get(tag)
    if definition is None:  # pragma: no cover - closed registry iteration
        raise ValueError(f"unknown DATAMIMIC element kind {tag!r}")
    content_variants = [
        {
            "type": "object",
            "properties": {"kind": {"const": mode.kind.value}, "value": {"type": "string", "minLength": 1}},
            "required": ["kind", "value"],
            "additionalProperties": False,
        }
        for mode in definition.content_modes
    ]
    content_schema: dict[str, object] = (
        {"anyOf": [*content_variants, {"type": _JSON_NULL}], "default": None}
        if content_variants
        else {"type": _JSON_NULL, "default": None}
    )
    children_schema: dict[str, object] = {
        "type": "array",
        "items": {"$ref": "#/$defs/DmJsonNodeV1"},
        "default": [],
    }
    node_schema: dict[str, object] = {
        "type": "object",
        "title": f"DM JSON {tag}",
        "properties": {
            "kind": {"const": tag, "type": "string"},
            "properties": property_schema(definition),
            "content": content_schema,
            "comment": {
                "type": "string",
                "minLength": 1,
                "description": "Business-friendly XML comment shown immediately before this descriptor node.",
            },
            "children": children_schema,
        },
        "required": ["kind"],
        "additionalProperties": False,
    }
    node_schema["x-datamimic-constraints"] = definition.rule_schema()
    node_schema["x-datamimic-bounded-strategy"] = definition.bounded_execution_profile.strategy.value
    node_schema["x-datamimic-singleton-children"] = sorted(definition.singleton_children)
    if (allowed_children := definition.allowed_children) is not None:
        node_schema["x-datamimic-valid-children"] = sorted(allowed_children)
        if not allowed_children:
            children_schema["maxItems"] = 0
        else:
            children_schema["items"] = {
                "oneOf": [
                    {"$ref": f"#/$defs/DmJsonNode_{_enum_member_name(child)}"}
                    for child in sorted({_document_kind(child, vocabulary) for child in allowed_children})
                ]
            }
    return node_schema


def property_schema(definition: ElementSchema) -> dict[str, object]:
    properties: dict[str, object] = {}
    required: list[str] = []
    tag = definition.canonical
    for name, field in definition.properties.items():
        field_schema = _inline_type_schema(field.json_schema())
        properties[name] = field_schema
        if field.required:
            required.append(name)
    if tag != EL_GENERATE:
        result: dict[str, object] = {
            "type": "object",
            "properties": properties,
            "additionalProperties": False,
            "default": {},
        }
        if required:
            result["required"] = required
        return result
    source_cardinality_names = {name for name, field in definition.properties.items() if field.name in _TRAVERSAL_JSON}
    source_properties = {name: value for name, value in properties.items() if name not in source_cardinality_names}
    source_properties[DM_JSON_TRAVERSAL_COUNT] = {
        "anyOf": [
            {"type": "integer", "minimum": 0},
            {"type": "string", "pattern": r"^\{.+\}$"},
        ],
        "description": "Exact number of source candidates requested for traversal.",
    }
    source_properties[DM_JSON_TRAVERSAL_LIMIT] = {
        "type": "integer",
        "minimum": 1,
        "description": "Maximum number of source candidates traversed.",
    }
    source_required = sorted(set(required).difference(source_cardinality_names) | {ATTR_SOURCE})
    generated_properties = {name: value for name, value in properties.items() if name != ATTR_SOURCE}
    generated_required = [name for name in required if name != ATTR_SOURCE]
    return {
        "oneOf": [
            {
                "title": "Source-driven generate properties",
                "type": "object",
                "properties": source_properties,
                "required": source_required,
                "additionalProperties": False,
            },
            {
                "title": "Generated or operation-driven generate properties",
                "type": "object",
                "properties": generated_properties,
                "required": generated_required,
                "additionalProperties": False,
            },
        ],
        "default": {},
    }


def _inline_type_schema(raw_schema: dict[str, object]) -> dict[str, object]:
    definitions = raw_schema.pop("$defs", {})

    def inline(value: object, stack: frozenset[str] = frozenset()) -> object:
        if isinstance(value, list):
            return [inline(item, stack) for item in value]
        if not isinstance(value, dict):
            return value
        reference = value.get("$ref")
        if isinstance(definitions, dict) and isinstance(reference, str) and reference.startswith("#/$defs/"):
            name = reference.rsplit("/", maxsplit=1)[-1]
            target = definitions.get(name)
            if isinstance(target, dict) and name not in stack:
                siblings = value.copy()
                siblings.pop("$ref")
                resolved = inline(target, stack | {name})
                if isinstance(resolved, dict):
                    inlined_siblings = inline(siblings, stack)
                    assert isinstance(inlined_siblings, dict)
                    return {**resolved, **inlined_siblings}
        return {key: inline(item, stack) for key, item in value.items()}

    inlined = inline(raw_schema)
    if not isinstance(inlined, dict):  # pragma: no cover - Pydantic contract
        raise TypeError("Pydantic field schema must be a JSON object")
    variants = inlined.get("anyOf")
    if isinstance(variants, list):
        scalar_variants = [
            variant for variant in variants if not isinstance(variant, dict) or variant.get("type") != _JSON_NULL
        ]
        if len(scalar_variants) == 1:
            inlined.pop("anyOf")
            inlined = {**scalar_variants[0], **inlined}
        elif scalar_variants:
            inlined["anyOf"] = scalar_variants
    return {str(key): value for key, value in inlined.items()}
