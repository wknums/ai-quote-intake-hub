"""Bounded document/schema validation and deterministic completeness scores."""

import base64
import binascii
import json
import math
from pathlib import PurePath

from fastapi import HTTPException
from jsonschema import Draft7Validator, FormatChecker
from jsonschema.exceptions import SchemaError, ValidationError

MAX_FILE_SIZE = 50 * 1024 * 1024
MAX_FILES = 20
MAX_BASE64_SIZE = 4 * ((MAX_FILE_SIZE + 2) // 3)
MAX_SCHEMA_SIZE = 65536
MAX_SCHEMA_DEPTH = 16
MIME_TYPES = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


def reject_constant(_value):
    raise ValueError("Nonfinite JSON number")


def parse_finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Nonfinite JSON number")
    return number


def parse_json(raw: str | bytes):
    return json.loads(raw, parse_constant=reject_constant, parse_float=parse_finite_float)


def validate_document(content: bytes, filename: str) -> tuple[bytes, str]:
    if (
        not filename or len(filename) > 255
        or any(c in filename for c in "/\\:")
        or any(ord(c) < 32 for c in filename)
    ):
        raise HTTPException(400, "A plain document filename is required")
    ext = PurePath(filename).suffix.lower()
    if ext not in MIME_TYPES:
        raise HTTPException(400, "Allowed document types: PDF, JPEG, PNG")
    if not content:
        raise HTTPException(400, "Document is empty")
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(413, "Document exceeds 50 MiB")
    magic = {".pdf": b"%PDF-", ".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff"}
    if not content.startswith(magic[ext]):
        raise HTTPException(400, "Document content does not match its filename type")
    return content, ext


def decode_document(encoded: str, filename: str) -> tuple[bytes, str]:
    if len(encoded) > MAX_BASE64_SIZE:
        raise HTTPException(413, "Document exceeds 50 MiB")
    try:
        content = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(400, "Document must be strict base64, without a data URL prefix") from exc
    if base64.b64encode(content).decode("ascii") != encoded:
        raise HTTPException(400, "Document must use canonical base64")
    return validate_document(content, filename)


def _validate_tree(value, depth=0):
    if depth > MAX_SCHEMA_DEPTH:
        raise HTTPException(400, "Schema exceeds maximum depth of 16")
    if isinstance(value, dict):
        # No resolver ever has a reason to perform network or file I/O.
        if any(key in value for key in ("$ref", "$dynamicRef", "$recursiveRef")):
            raise HTTPException(400, "Schema references are unsupported; inline definitions")
        for item in value.values():
            _validate_tree(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _validate_tree(item, depth + 1)


def validate_schema(raw: str | bytes | dict) -> dict:
    try:
        if isinstance(raw, dict):
            raw = json.dumps(raw, allow_nan=False)
        size = len(raw) if isinstance(raw, bytes) else len(raw.encode("utf-8"))
        if size > MAX_SCHEMA_SIZE:
            raise HTTPException(400, "Schema exceeds 65536 byte limit")
        schema = parse_json(raw)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise HTTPException(400, "Invalid JSON schema") from exc
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise HTTPException(400, "Schema root type must be 'object'")
    if not isinstance(schema.get("properties"), dict):
        raise HTTPException(400, "Schema must define a properties map")
    _validate_tree(schema)
    if schema.get("$schema", "http://json-schema.org/draft-07/schema#") not in {
        "http://json-schema.org/draft-07/schema#", "https://json-schema.org/draft-07/schema#",
    }:
        raise HTTPException(400, "Only JSON Schema Draft 7 is supported")
    try:
        Draft7Validator.check_schema(schema)
    except SchemaError as exc:
        raise HTTPException(400, "Invalid JSON Schema Draft 7 definition") from exc
    scoring = schema.get("x-extraction-confidence")
    if scoring is not None:
        if not isinstance(scoring, dict):
            raise HTTPException(400, "Invalid confidence configuration")
        for name in ("item_field_groups", "document_field_groups"):
            groups = scoring.get(name, [])
            if not isinstance(groups, list) or any(
                not isinstance(group, list) or not group
                or any(not isinstance(field, str) or not field for field in group)
                for group in groups
            ):
                raise HTTPException(400, "Invalid confidence field groups")
        weights = [scoring.get("item_weight", 0.8), scoring.get("document_weight", 0.2)]
        if any(isinstance(w, bool) or not isinstance(w, (int, float)) for w in weights):
            raise HTTPException(400, "Invalid confidence weights")
        try:
            weights = [float(w) for w in weights]
        except OverflowError as exc:
            raise HTTPException(400, "Invalid confidence weights") from exc
        if any(not math.isfinite(w) or w < 0 for w in weights) or not math.isfinite(sum(weights)) or sum(weights) <= 0:
            raise HTTPException(400, "Invalid confidence weights")
    return schema


def _has_value(value):
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (dict, list)):
        return bool(value)
    return True  # Zero and False are evidence, not missing fields.


def _group_score(data, groups):
    return sum(any(_has_value(data.get(field)) for field in group) for group in groups) / len(groups) if groups else 0.0


def _has_evidence(value):
    """Scores, type labels and missing-field diagnostics are not document evidence."""
    if isinstance(value, dict):
        non_evidence = {
            "confidence", "overall_confidence", "document_type",
            "missing_or_unclear_fields", "metadata", "_metadata",
        }
        return any(_has_evidence(item) for key, item in value.items() if key not in non_evidence)
    if isinstance(value, list):
        return any(_has_evidence(item) for item in value)
    return _has_value(value)


def validate_confidence(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        raise ValueError("Confidence must be a finite number between 0 and 1")
    return float(value)


def finalize_extraction(data: object, schema: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("Extraction is not an object")
    if not _has_evidence(data):
        raise ValueError("Extraction contained no evidenced data")
    scoring = schema.get("x-extraction-confidence")
    if scoring is not None:
        items = data.get("items", [])
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise ValueError("Extraction items are not objects")
        scores = []
        for item in items:
            score = round(_group_score(item, scoring.get("item_field_groups", [])), 2)
            item["confidence"] = score
            scores.append(score)
        item_weight = scoring.get("item_weight", 0.8)
        doc_weight = scoring.get("document_weight", 0.2)
        average = sum(scores) / len(scores) if scores else 0.0
        data["overall_confidence"] = round(
            (average * item_weight + _group_score(data, scoring.get("document_field_groups", [])) * doc_weight)
            / (item_weight + doc_weight), 2,
        )
        missing = data.get("missing_or_unclear_fields", [])
        if isinstance(missing, list):
            data["missing_or_unclear_fields"] = [
                field for field in missing if "confidence" not in str(field).lower()
            ]
    try:
        Draft7Validator(schema, format_checker=FormatChecker()).validate(data)
    except ValidationError as exc:
        raise ValueError("Extraction does not conform to target schema") from exc
    return data
