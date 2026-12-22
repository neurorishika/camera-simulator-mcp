"""Validate the versioned wire input before numerical work."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from itertools import islice
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

MAX_REQUEST_BYTES = 12 * 1024 * 1024
MAX_ERROR_COUNT = 256
MAX_JSON_DEPTH = 64
MAX_BOUND_PARAMETERS = 16


def _path(parts) -> str:
    path = ""
    for part in parts:
        member = "/" + str(part).replace("~", "~0").replace("/", "~1")
        if len(path) + len(member) > 512:
            break
        path += member
    return path


@dataclass(frozen=True, slots=True)
class InputIssue:
    path: str
    code: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"path": self.path, "code": self.code, "message": self.message}


class InvalidRequest(ValueError):
    def __init__(self, *issues: InputIssue):
        self.issues = issues[:MAX_ERROR_COUNT]
        super().__init__(self.issues[0].message)


class _ObjectPairs(list):
    """Keep object keys distinct from array elements until duplicate checks finish."""


def _fail(path: str, code: str, message: str):
    raise InvalidRequest(InputIssue(path, code, message))


def load_json(payload: str | bytes) -> Any:
    """Decode a JSON value and reject duplicate keys at the nested member path."""
    try:
        parsed = json.loads(payload, object_pairs_hook=_ObjectPairs)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise InvalidRequest(InputIssue("", "schema_violation", "Malformed JSON.")) from exc

    def restore(value, parts=()):
        if len(parts) > MAX_JSON_DEPTH:
            _fail(_path(parts[:MAX_JSON_DEPTH]), "limit_reached", "JSON nesting exceeds 64 levels.")
        if isinstance(value, _ObjectPairs):
            result = {}
            for key, item in value:
                member = (*parts, key)
                if key in result:
                    _fail(_path(member), "duplicate_key", "JSON object keys must be unique.")
                result[key] = restore(item, member)
            return result
        if isinstance(value, list):
            return [restore(item, (*parts, index)) for index, item in enumerate(value)]
        return value

    return restore(parsed)


@lru_cache
def load_schema(name: str) -> dict[str, Any]:
    """Load an installed schema or the same file from a source checkout."""
    if name not in {"request", "response"}:
        raise ValueError(f"Unknown tool schema {name!r}")
    filename = f"{name}.schema.json"
    try:
        resource = files("camera_simulator_mcp.schemas.v1").joinpath(filename)
    except ModuleNotFoundError:
        resource = Path(__file__).resolve().parents[1] / "schemas" / "v1" / filename
    return json.loads(resource.read_text(encoding="utf-8"))


@lru_cache
def _validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(load_schema(name))


def _finite_json(value, parts=()):
    if len(parts) > MAX_JSON_DEPTH:
        _fail(_path(parts[:MAX_JSON_DEPTH]), "limit_reached", "JSON nesting exceeds 64 levels.")
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        try:
            finite = math.isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
            _fail(_path(parts), "non_finite_number", "Use a finite representable number.")
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                _fail(_path(parts), "schema_violation", "JSON object keys must be strings.")
            _finite_json(item, (*parts, key))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _finite_json(item, (*parts, index))


def _discriminated_errors(error: ValidationError):
    if error.validator != "oneOf" or not isinstance(error.instance, dict):
        yield error
        return
    for name in ("mode", "kind"):
        if name not in error.instance:
            continue
        selected = [
            index
            for index, branch in enumerate(error.validator_value)
            if branch.get("properties", {}).get(name, {}).get("const") == error.instance[name]
        ]
        if len(selected) == 1:
            index = selected[0]
            for child in error.context:
                if child.schema_path and child.schema_path[0] == index:
                    yield from _discriminated_errors(child)
            return
    yield error


def _schema_issues(error: ValidationError):
    for issue in _discriminated_errors(error):
        parts = tuple(issue.absolute_path)
        if issue.validator == "required":
            for key in issue.validator_value:
                if key not in issue.instance:
                    yield InputIssue(_path((*parts, key)), "schema_violation", "Required field is missing.")
        elif issue.validator == "additionalProperties":
            properties = issue.schema["properties"]
            for key in issue.instance:
                if key not in properties:
                    yield InputIssue(_path((*parts, key)), "schema_violation", "Unknown field for this mode or object.")
        elif issue.validator == "oneOf" and isinstance(issue.instance, dict) and (
            tag := next(
                (key for key in ("mode", "kind") if all(
                    "const" in branch.get("properties", {}).get(key, {})
                    for branch in issue.validator_value
                )), None,
            )
        ):
            choices = ", ".join(repr(branch["properties"][tag]["const"]) for branch in issue.validator_value)
            yield InputIssue(_path((*parts, tag)), "schema_violation", f"Choose one of: {choices}.")
        else:
            constraint = issue.validator
            message = "Value does not satisfy the request schema."
            if constraint in {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "maxItems",
                              "minItems", "minLength", "maxLength"}:
                message = f"Value violates the {constraint} limit ({issue.validator_value})."
            elif constraint == "const":
                message = f"Expected {issue.validator_value!r}."
            elif constraint == "enum":
                choices = ", ".join(repr(choice) for choice in issue.validator_value)
                message = f"Choose one of: {choices}."
            elif constraint == "type":
                message = f"Expected JSON type {issue.validator_value}."
            yield InputIssue(_path(parts), "schema_violation", message)


def _read_pointer(request, pointer: str):
    current = request
    for encoded in pointer.split("/")[1:]:
        part = encoded.replace("~1", "/").replace("~0", "~")
        if isinstance(current, list):
            if not part.isascii() or not part.isdecimal() or (len(part) > 1 and part[0] == "0"):
                raise KeyError(part)
            if len(part) > 9 or (index := int(part)) >= len(current):
                raise KeyError(part)
            current = current[index]
        elif isinstance(current, dict):
            current = current[part]
        else:
            raise KeyError(part)
    return current


def _critical_paths(request):
    ignored = {
        "id", "applicability", "appearance", "evidence", "kind", "mode", "pivot",
        "media_type", "pattern", "required", "quantity",
    }

    def leaves(value, path):
        if isinstance(value, dict):
            for key, item in value.items():
                if key not in ignored:
                    yield from leaves(item, (*path, key))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                yield from leaves(item, (*path, index))
        else:
            yield _path(path)

    for key in ("camera", "optics", "target", "exposure", "mount", "image_circle"):
        if key in request:
            yield from leaves(request[key], (key,))
    if "mount" in request["reference"]:
        yield from leaves(request["reference"]["mount"], ("reference", "mount"))


def _provenance(request):
    records = {}
    bounded_count = 0
    for index, record in enumerate(request["provenance"]):
        path = record["path"]
        source = f"/provenance/{index}"
        if path in records:
            _fail(source + "/path", "inconsistent_input", "Provide one provenance record per input path.")
        if path.split("/")[1] not in {
            "camera", "optics", "target", "exposure", "mount", "image_circle", "reference",
            "features", "constraints", "coverage", "candidate_configuration",
        }:
            _fail(source + "/path", "invalid_reference", "Provenance must point to a declared assembly input.")
        try:
            value = _read_pointer(request, path)
        except KeyError:
            _fail(source + "/path", "invalid_reference", "Provenance path does not resolve in this request.")
        records[path] = record
        if "bounds" not in record:
            continue
        bounded_count += 1
        if bounded_count > MAX_BOUND_PARAMETERS:
            _fail(source + "/bounds", "limit_reached", "At most 16 input paths may have uncertainty bounds.")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            _fail(source + "/path", "invalid_reference", "Uncertainty bounds require a numeric input leaf.")
        limits = record["bounds"]
        if not limits["minimum"] <= value <= limits["maximum"]:
            _fail(source + "/bounds", "out_of_bounds", "Bounds must be ordered and include the nominal input.")

    for leaf in _critical_paths(request):
        if not any(leaf == path or leaf.startswith(path + "/") for path in records):
            _fail(leaf, "invalid_reference", "Decision-critical input requires provenance at this path or its parent.")


def _check_semantics(request):
    full_width, full_height = request["camera"]["full_size_px"]
    crop = request["camera"].get("active_crop")
    if crop:
        x, y = crop["origin_px"]
        width, height = crop["size_px"]
        if x + width > full_width or y + height > full_height:
            _fail("/camera/active_crop", "out_of_bounds", "The active crop must fit within the full sensor.")
    else:
        width, height = full_width, full_height
    native = request["render"].get("native_crop")
    if native:
        nx, ny = native["origin_px"]
        nw, nh = native["size_px"]
        if nx + nw > width or ny + nh > height:
            _fail("/render/native_crop", "out_of_bounds", "The native crop must fit within the active frame.")

    for group in ("features", "constraints"):
        seen = set()
        for index, item in enumerate(request.get(group, [])):
            location = f"/{group}/{index}"
            if item["id"] in seen:
                _fail(location + "/id", "inconsistent_input", f"Duplicate {group} ID.")
            seen.add(item["id"])
            if group == "constraints":
                allowed = item["allowed"]
                if allowed["minimum"] > allowed["maximum"]:
                    _fail(location + "/allowed", "out_of_bounds", "Constraint bounds must be ordered.")
                continue
            if item["start_target_mm"] == item["end_target_mm"]:
                _fail(location + "/end_target_mm", "inconsistent_input", "Feature endpoints must be distinct.")
            for key in ("start_target_mm", "end_target_mm"):
                if any(abs(coordinate) > extent / 2
                       for coordinate, extent in zip(item[key], request["target"]["size_mm"], strict=True)):
                    _fail(location + "/" + key, "out_of_bounds", "Feature endpoint is outside the target.")

    fixed = {
        "sensor_and_full_readout": "sensor_configuration_id",
        "optical_train": "optical_train_id",
        "focus_setting": "focus_setting_id",
        "axial_spacing": "spacing_setting_id",
        "lens_pose": "alignment_setting_id",
    }
    candidate = request["candidate_configuration"]
    reference = request["reference"]["configuration"]
    for name in request["reference"]["fixed_quantities"]:
        if (identity := fixed.get(name)) and candidate[identity] != reference[identity]:
            _fail(
                f"/candidate_configuration/{identity}", "inconsistent_input",
                f"The {name} input is declared fixed but its candidate and reference identities differ.",
            )
    _provenance(request)


def _normalize_integer_fields(request):
    # JSON Schema accepts integral floats as integers. Use native ints for
    # dimensions and indices passed to array, grid, and image operations.
    def normalize(obj, field):
        obj[field] = [int(value) for value in obj[field]]

    normalize(request["camera"], "full_size_px")
    normalize(request["coverage"], "focus_grid_size")
    for crop in (request["camera"].get("active_crop"), request["render"].get("native_crop")):
        if crop is not None:
            normalize(crop, "origin_px")
            normalize(crop, "size_px")
    render = request["render"]
    if "max_motion_samples" in render:
        render["max_motion_samples"] = int(render["max_motion_samples"])
    stop = request["optics"].get("aperture_stop")
    if stop is not None:
        stop["surface_index"] = int(stop["surface_index"])


def validate_request(payload: Mapping[str, Any] | str | bytes) -> dict[str, Any]:
    """Return a validated, independent copy in the declared mm/s/rad units."""
    if isinstance(payload, (bytes, str)):
        try:
            raw = payload if isinstance(payload, bytes) else payload.encode("utf-8", errors="strict")
        except UnicodeError as exc:
            raise InvalidRequest(InputIssue("", "schema_violation", "Request must be valid UTF-8 JSON.")) from exc
        if len(raw) > MAX_REQUEST_BYTES:
            _fail("", "limit_reached", "Request JSON exceeds 12 MiB.")
        try:
            request = load_json(raw.decode("utf-8", errors="strict"))
        except UnicodeError as exc:
            raise InvalidRequest(InputIssue("", "schema_violation", "Request must be valid UTF-8 JSON.")) from exc
        _finite_json(request)
    else:
        _finite_json(payload)
        try:
            raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
            raise InvalidRequest(InputIssue("", "schema_violation", "Request must contain JSON values.")) from exc
        if len(raw) > MAX_REQUEST_BYTES:
            _fail("", "limit_reached", "Request JSON exceeds 12 MiB.")
        request = json.loads(raw)

    issues = []
    for error in _validator("request").iter_errors(request):
        issues.extend(islice(_schema_issues(error), MAX_ERROR_COUNT - len(issues)))
        if len(issues) == MAX_ERROR_COUNT:
            break
    if issues:
        raise InvalidRequest(*dict.fromkeys(issues))
    _check_semantics(request)
    _normalize_integer_fields(request)
    return request


def validate_response(response: dict[str, Any]) -> None:
    """Enforce the exact output schema and JSON number contract."""
    _finite_json(response)
    _validator("response").validate(response)
