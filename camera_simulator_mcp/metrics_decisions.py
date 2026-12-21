"""Wire serialization and conservative decision rules for prepared geometry."""

from collections.abc import Mapping
from dataclasses import asdict
from fractions import Fraction
from math import isfinite
from typing import Any

from .geometry_contract import (
    BoundedExtremum, Extremum, Interval, Known, Observation, ParameterInterval,
    ParameterValue, SampledExtremum, Segment, Unavailable, Vec2, Witness,
)

Wire = dict[str, Any]
UNREQUESTED = Unavailable("tolerance_not_supplied", "No applicable threshold was supplied.")
UNBOUNDED = Unavailable("bound_unavailable", "A bound over the entire requested domain is unavailable.")
FOCUS_GATE = Unavailable(
    "outside_verified_envelope",
    "Quantitative defocus decisions require bench-verified blur over the decision domain.",
)
NO_REQUIREMENTS = Unavailable("not_applicable", "No applicable requirements were supplied.")
UNRESOLVED_CODES = {"bound_unavailable", "limit_reached", "invalid_mapping", "counterexample"}


def reason(value: Unavailable) -> Wire:
    return {"code": value.code, "detail": value.detail}


def unresolved(value: Unavailable, *, decision: bool = False) -> Wire:
    state = "indeterminate" if decision and value.code in UNRESOLVED_CODES else "unavailable"
    return {"state": state, "reason": reason(value)}


def passed() -> Wire:
    return {"state": "pass", "basis": "conservative_proof"}


def failed(code="counterexample", detail="A conservative bound establishes a violation.") -> Wire:
    return {"state": "fail", "basis": "conservative_proof", "reason": {"code": code, "detail": detail}}


def indeterminate(code, detail: str) -> Wire:
    return {"state": "indeterminate", "reason": {"code": code, "detail": detail}}


def joint(decisions: list[Wire]) -> Wire:
    if not decisions:
        return unresolved(NO_REQUIREMENTS)
    for decision in decisions:
        if decision["state"] == "fail":
            return decision
    for decision in decisions:
        if decision["state"] in {"indeterminate", "unavailable"}:
            return {"state": "indeterminate", "reason": decision["reason"]}
    return passed()


def metadata(value: Known | BoundedExtremum | SampledExtremum) -> Wire:
    return {
        "validation": value.validation,
        "provenance_paths": list(dict.fromkeys(value.provenance_paths)),
        "assumption_paths": list(dict.fromkeys(value.assumption_paths)),
    }


def observation(value: Observation, convert=lambda value: value) -> Wire:
    if isinstance(value, Unavailable):
        return unresolved(value)
    return {"state": "available", "value": convert(value.value), **metadata(value)}


def witness_wire(value: Witness) -> Wire:
    result = {
        "target_mm": list(value.target_mm), "time_s": value.time_s, "value": value.value,
        "parameters": [asdict(parameter) for parameter in value.parameters],
    }
    if value.other_time_s is not None:
        result["other_time_s"] = value.other_time_s
    if value.enclosure is not None:
        result["enclosure"] = asdict(value.enclosure)
    return result


def extremum_wire(value: Extremum) -> Wire:
    if isinstance(value, Unavailable):
        return unresolved(value)
    if isinstance(value, SampledExtremum):
        if not value.samples:
            return unresolved(value.reason)
        return {"state": "sampled", "reason": reason(value.reason),
                "samples": [witness_wire(sample) for sample in value.samples], **metadata(value)}
    return {"state": "bounded", "extremum_interval": asdict(value.extremum_interval),
            "samples": [witness_wire(sample) for sample in value.samples], **metadata(value)}


def interval_decision(interval: Interval, threshold: float, lower_limit: bool) -> Wire:
    if not (isfinite(interval.minimum) and isfinite(interval.maximum)
            and interval.minimum <= interval.maximum):
        return unresolved(UNBOUNDED, decision=True)
    best = interval.maximum if lower_limit else interval.minimum
    worst = interval.minimum if lower_limit else interval.maximum
    if violates(best, threshold, lower_limit):
        return failed()
    if not violates(worst, threshold, lower_limit):
        return passed()
    return unresolved(UNBOUNDED, decision=True)


def violates(value: float, threshold: float, lower_limit: bool) -> bool:
    return value < threshold if lower_limit else value > threshold


def admissible_parameters(
    parameters: tuple[ParameterValue, ...], box: tuple[ParameterInterval, ...],
) -> bool:
    by_path = {item.path: item.value for item in parameters}
    return len(parameters) == len(by_path) == len(box) and all(
        item.path in by_path and item.bounds.minimum <= by_path[item.path] <= item.bounds.maximum
        for item in box
    )


def pointer_tokens(path: str) -> list[str]:
    return [key.replace("~1", "/").replace("~0", "~") for key in path.split("/")[1:]]


def pointer_value(request: Mapping[str, Any], path: str) -> float:
    value = request
    for key in pointer_tokens(path):
        value = value[int(key) if isinstance(value, (list, tuple)) else key]
    return value


def witness_domain(
    point: Vec2, time: float, parameters: tuple[ParameterValue, ...],
    request: Mapping[str, Any], feature_index: int, segment: Segment, duration: float,
    box: tuple[ParameterInterval, ...], other_time: float | None = None,
) -> bool:
    if not admissible_parameters(parameters, box) or not all(isfinite(x) for x in point):
        return False
    start, end = list(segment.start_target_mm), list(segment.end_target_mm)
    for parameter in parameters:
        if parameter.path == "/exposure/duration_s":
            duration = parameter.value
        keys = pointer_tokens(parameter.path)
        if keys[:2] == ["features", str(feature_index)] and len(keys) == 4:
            if keys[2] == "start_target_mm":
                start[int(keys[3])] = parameter.value
            elif keys[2] == "end_target_mm":
                end[int(keys[3])] = parameter.value
    if not 0 <= time <= duration or (other_time is not None and not 0 <= other_time <= duration):
        return False
    # Exact collinearity in the declared binary-float data prevents promoting
    # an approximate sample slightly off the segment into a certificate.
    a, b = (tuple(map(Fraction, vertex)) for vertex in (start, end))
    p = tuple(map(Fraction, point))
    dx, dy = b[0] - a[0], b[1] - a[1]
    x, y = p[0] - a[0], p[1] - a[1]
    target_size = dict((item.path, item.value) for item in parameters)
    width, height = [
        target_size.get(f"/target/size_mm/{axis}", nominal)
        for axis, nominal in enumerate(request["target"]["size_mm"])
    ]
    return (
        (dx != 0 or dy != 0) and x * dy == y * dx
        and min(a[0], b[0]) <= p[0] <= max(a[0], b[0])
        and min(a[1], b[1]) <= p[1] <= max(a[1], b[1])
        and abs(p[0]) <= Fraction(width) / 2 and abs(p[1]) <= Fraction(height) / 2
    )


def dependency_records(records, dependencies) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Resolve metric input dependencies to provenance records by JSON Pointer."""
    applicable = {}
    for dependency in dependencies:
        ancestors = [
            record for record in records
            if dependency == record["path"] or dependency.startswith(record["path"] + "/")
        ]
        if ancestors:
            closest = max(ancestors, key=lambda record: len(record["path"]))
            applicable[closest["path"]] = closest["kind"]
        for record in records:
            if record["path"].startswith(dependency + "/"):
                applicable[record["path"]] = record["kind"]
    return tuple(sorted(applicable)), tuple(sorted(
        path for path, kind in applicable.items() if kind == "assumed"
    ))
