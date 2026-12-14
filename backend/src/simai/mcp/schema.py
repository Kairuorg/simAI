"""A small JSON Schema subset for remote MCP tool parameters (no new dependency).

``check_schema`` decides whether a remote ``inputSchema`` is supported; tools with
anything else (network ``$ref``, ``patternProperties``, ``if/then``, ``x-mcp-header``...)
stay disabled. ``validate`` checks arguments the model sends against a supported
schema before they leave SimAI. Unknown annotation keywords (``title``, ``description``,
``default``, ``examples``, ``format``...) are ignored, like JSON Schema does.
"""

import json
import re
from typing import Any, cast

MAX_DEPTH = 8
MAX_SCHEMA_CHARS = 16_000
DESCRIPTION_CHARS = 300
TYPES = frozenset({"object", "array", "string", "integer", "number", "boolean", "null"})
STRUCTURAL = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "const",
        "anyOf",
        "oneOf",
        "allOf",
        "$ref",
        "$defs",
        "definitions",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "minItems",
        "maxItems",
    }
)
IGNORED = frozenset(
    {
        "$schema",
        "$id",
        "$comment",
        "title",
        "description",
        "default",
        "examples",
        "format",
        "deprecated",
        "readOnly",
        "writeOnly",
        "contentMediaType",
        "contentEncoding",
        "uniqueItems",
        # Not evaluated: a remote regular expression could be made to backtrack for
        # minutes (ReDoS). The server checks its own patterns.
        "pattern",
    }
)
_LOCAL_REF = re.compile(r"^#/(\$defs|definitions)/([A-Za-z0-9_.\-]{1,100})$")


class SchemaError(ValueError):
    """The schema is not supported (``check_schema``) or arguments are invalid."""


Schema = dict[str, Any]


def _defs(root: Schema) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in ("$defs", "definitions"):
        value = root.get(key)
        if isinstance(value, dict):
            out.update(cast(dict[str, Any], value))
    return out


def _resolve(root: Schema, ref: str) -> Schema:
    match = _LOCAL_REF.match(ref)
    if match is None:
        raise SchemaError(f"unsupported $ref {ref[:60]!r}")
    target = _defs(root).get(match.group(2))
    if not isinstance(target, dict):
        raise SchemaError(f"unknown $ref {ref[:60]!r}")
    return cast(Schema, target)


def check_schema(schema: Any) -> Schema:
    """Return the schema if it is a supported object schema, else raise SchemaError."""
    if not isinstance(schema, dict):
        raise SchemaError("inputSchema must be an object")
    root = cast(Schema, schema)
    if len(json.dumps(root, ensure_ascii=False)) > MAX_SCHEMA_CHARS:
        raise SchemaError("inputSchema is too large")
    if root.get("type") != "object":
        raise SchemaError("inputSchema must have type object")
    _check(root, root, 0)
    return root


def _check_keywords(schema: Schema) -> None:
    for key in schema:
        if key.startswith("x-"):
            raise SchemaError(f"unsupported extension {key[:40]!r}")
        if key not in STRUCTURAL and key not in IGNORED:
            raise SchemaError(f"unsupported keyword {key[:40]!r}")
    kind: Any = schema.get("type")
    kinds = cast(list[Any], kind if isinstance(kind, list) else [kind] if kind is not None else [])
    for k in kinds:
        if k not in TYPES:
            raise SchemaError(f"unsupported type {k!r}")


def _children(schema: Schema) -> list[Any]:
    """Every subschema of a node (properties, items, combinators, definitions)."""
    out: list[Any] = []
    props = schema.get("properties", {})
    if not isinstance(props, dict):
        raise SchemaError("properties must be an object")
    out.extend(cast(dict[str, Any], props).values())
    if "items" in schema:
        out.append(schema["items"])
    if isinstance(schema.get("additionalProperties"), dict):
        out.append(schema["additionalProperties"])
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            branches = schema[key]
            if not isinstance(branches, list) or not branches:
                raise SchemaError(f"{key} must be a non-empty list")
            out.extend(cast(list[Any], branches))
    out.extend(_defs(schema).values())
    return out


def _check(root: Schema, node: Any, depth: int) -> None:
    if depth > MAX_DEPTH:
        raise SchemaError("inputSchema is nested too deeply")
    if isinstance(node, bool):
        return
    if not isinstance(node, dict):
        raise SchemaError("schema node must be an object")
    schema = cast(Schema, node)
    _check_keywords(schema)
    if "$ref" in schema:
        _check(root, _resolve(root, str(schema["$ref"])), depth + 1)
    for sub in _children(schema):
        _check(root, sub, depth + 1)


def trim_descriptions(schema: Any) -> Any:
    """Copy of the schema with every ``description``/``title`` cut to a short length."""
    if isinstance(schema, dict):
        out: dict[str, Any] = {}
        for key, value in cast(dict[str, Any], schema).items():
            if key in {"description", "title"} and isinstance(value, str):
                out[key] = value[:DESCRIPTION_CHARS]
            else:
                out[key] = trim_descriptions(value)
        return out
    if isinstance(schema, list):
        return [trim_descriptions(v) for v in cast(list[Any], schema)]
    return schema


def _type_ok(kind: str, value: Any) -> bool:
    if kind == "null":
        return value is None
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, int | float) and not isinstance(value, bool)
    if kind == "string":
        return isinstance(value, str)
    if kind == "array":
        return isinstance(value, list)
    return isinstance(value, dict)


def validate(schema: Schema, value: Any) -> None:
    """Raise SchemaError with a short path-qualified message if ``value`` is invalid."""
    _validate(schema, schema, value, "$", 0)


def _validate(root: Schema, node: Any, value: Any, path: str, depth: int) -> None:
    if depth > MAX_DEPTH * 2:
        raise SchemaError(f"{path}: too deeply nested")
    if node is True:
        return
    if node is False:
        raise SchemaError(f"{path}: not allowed")
    schema = cast(Schema, node)
    if "$ref" in schema:
        _validate(root, _resolve(root, str(schema["$ref"])), value, path, depth + 1)
    kind: Any = schema.get("type")
    if kind is not None:
        kinds = cast(list[str], kind if isinstance(kind, list) else [kind])
        if not any(_type_ok(k, value) for k in kinds):
            raise SchemaError(f"{path}: expected {' or '.join(kinds)}")
    if "enum" in schema and value not in cast(list[Any], schema["enum"]):
        raise SchemaError(f"{path}: not one of the allowed values")
    if "const" in schema and value != schema["const"]:
        raise SchemaError(f"{path}: must be {schema['const']!r}")
    if isinstance(value, str):
        _check_string(schema, value, path)
    elif isinstance(value, int | float) and not isinstance(value, bool):
        _check_number(schema, value, path)
    elif isinstance(value, list):
        _check_array(root, schema, cast(list[Any], value), path, depth)
    elif isinstance(value, dict):
        _check_object(root, schema, cast(dict[str, Any], value), path, depth)
    _check_combinators(root, schema, value, path, depth)


def _check_string(schema: Schema, value: str, path: str) -> None:
    if len(value) < int(schema.get("minLength", 0)):
        raise SchemaError(f"{path}: too short")
    if "maxLength" in schema and len(value) > int(schema["maxLength"]):
        raise SchemaError(f"{path}: too long")


def _check_number(schema: Schema, value: float, path: str) -> None:
    low, high = schema.get("minimum"), schema.get("maximum")
    if (low is not None and value < low) or (
        "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]
    ):
        raise SchemaError(f"{path}: below the minimum")
    if (high is not None and value > high) or (
        "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]
    ):
        raise SchemaError(f"{path}: above the maximum")


def _check_array(root: Schema, schema: Schema, items: list[Any], path: str, depth: int) -> None:
    if len(items) < int(schema.get("minItems", 0)):
        raise SchemaError(f"{path}: too few items")
    if "maxItems" in schema and len(items) > int(schema["maxItems"]):
        raise SchemaError(f"{path}: too many items")
    if "items" in schema:
        for i, item in enumerate(items):
            _validate(root, schema["items"], item, f"{path}[{i}]", depth + 1)


def _check_object(root: Schema, schema: Schema, obj: dict[str, Any], path: str, depth: int) -> None:
    props = cast(dict[str, Any], schema.get("properties", {}))
    for name in cast(list[str], schema.get("required", [])):
        if name not in obj:
            raise SchemaError(f"{path}.{name}: required")
    extra = schema.get("additionalProperties", True)
    for name, item in obj.items():
        if name in props:
            _validate(root, props[name], item, f"{path}.{name}", depth + 1)
        elif extra is False:
            raise SchemaError(f"{path}.{name[:40]}: unexpected property")
        elif isinstance(extra, dict):
            _validate(root, extra, item, f"{path}.{name[:40]}", depth + 1)


def _check_combinators(root: Schema, schema: Schema, value: Any, path: str, depth: int) -> None:
    for sub in cast(list[Any], schema.get("allOf", [])):
        _validate(root, sub, value, path, depth + 1)
    if "anyOf" in schema and not _passes_any(root, schema["anyOf"], value, path, depth):
        raise SchemaError(f"{path}: matches none of the allowed forms")
    if "oneOf" in schema:
        matches = sum(_passes(root, sub, value, path, depth) for sub in schema["oneOf"])
        if matches != 1:
            raise SchemaError(f"{path}: must match exactly one allowed form")


def _passes(root: Schema, node: Any, value: Any, path: str, depth: int) -> bool:
    try:
        _validate(root, node, value, path, depth + 1)
    except SchemaError:
        return False
    return True


def _passes_any(root: Schema, branches: Any, value: Any, path: str, depth: int) -> bool:
    return any(_passes(root, sub, value, path, depth) for sub in cast(list[Any], branches))
