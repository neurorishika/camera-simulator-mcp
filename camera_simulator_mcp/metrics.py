"""Public metric and decision evaluation for one prepared camera assembly."""

from collections.abc import Mapping
from dataclasses import fields
from typing import Any

from .geometry_contract import ConstraintEvaluation, Geometry, Interval, ParameterInterval, Unavailable
from .metrics_decisions import (
    Wire, failed, indeterminate, interval_decision, joint, observation, passed, unresolved,
)
from .metrics_features import Budget, evaluate_features
from .metrics_grid import evaluate_grid


def uncertainty_box(request: Mapping[str, Any]) -> tuple[ParameterInterval, ...]:
    """The normalized request's closed Cartesian product, in provenance order."""
    return tuple(
        ParameterInterval(record["path"], Interval(**record["bounds"]))
        for record in request["provenance"] if "bounds" in record
    )


def _margins(margins):
    return {"left": margins.left_px, "right": margins.right_px,
            "top": margins.top_px, "bottom": margins.bottom_px}


def _intersection(intersection):
    result = {"kind": intersection.kind}
    if intersection.kind == "point":
        result["target_mm"] = list(intersection.points_target_mm[0])
    elif intersection.kind == "segment":
        start, end = intersection.points_target_mm
        result.update(start_target_mm=list(start), end_target_mm=list(end))
    return result


def _circle_decision(margin, box):
    if isinstance(margin, Unavailable):
        return unresolved(margin, decision=True)
    if box:
        return indeterminate(
            "bound_unavailable", "The active sensor's image-circle margin is available at the nominal setting only.",
        )
    return interval_decision(Interval(margin.value, margin.value), 0.0, True)


def _requested_constraints(requested, evaluated):
    by_id = {constraint.id: constraint for constraint in evaluated}
    constraints = []
    for item in requested:
        key, required = item["id"], item["required"]
        evaluation = by_id.get(key)
        if evaluation is None or evaluation.required != required:
            evaluation = ConstraintEvaluation(
                key, required, "unknown", Unavailable(
                    "required_constraint_unknown",
                    f"Geometry has no evaluation matching constraint {key} and its requested required status.",
                ),
            )
        constraints.append(evaluation)
    return constraints


def _constraint_decisions(constraints, box):
    decisions = []
    for constraint in constraints:
        if not constraint.required:
            continue
        if box or constraint.status == "unknown":
            decisions.append(indeterminate(
                "required_constraint_unknown",
                f"Required constraint {constraint.id} has no verified result over the decision scope.",
            ))
        elif constraint.status == "exceeded":
            decisions.append(failed(
                "required_constraint_exceeded", f"Required constraint {constraint.id} is exceeded.",
            ))
        else:
            decisions.append(passed())
    return decisions


def evaluate_metrics(request: Mapping[str, Any], geometry: Geometry) -> Wire:
    """Return schema-shaped metric fields. The request and geometry must share a nominal setting."""
    summary = geometry.summary
    box = uncertainty_box(request)
    budget = Budget()
    features = evaluate_features(request, geometry, box, budget)
    grid = evaluate_grid(request, geometry, box, budget)
    area_requirements = [
        grid[key] for threshold, key in (
            ("minimum_visible_fraction", "whole_target_visibility_decision"),
            ("minimum_visible_and_in_focus_fraction", "whole_target_focus_decision"),
        ) if threshold in request["coverage"]
    ]
    constraints = _requested_constraints(request.get("constraints", ()), summary.constraints)
    assembly = joint([
        *[feature["joint_decision"] for feature in features if feature["requirements"]],
        *area_requirements, *_constraint_decisions(constraints, box),
    ])
    circle = summary.image_circle_active_sensor_minimum_margin_mm
    return {
        "constraints": [
            {"id": constraint.id, "required": constraint.required, "status": constraint.status,
             "value": observation(constraint.value)}
            for constraint in constraints
        ],
        "mount": {field.name: observation(getattr(summary.mount, field.name)) for field in fields(summary.mount)},
        "distortion_applied": observation(summary.distortion_applied),
        "front_lens_proxy_applied": list(summary.front_lens_proxy_paths),
        "field_of_view_at_target_plane_mm": observation(summary.field_of_view_at_start_target_plane_mm, list),
        "active_frame_margins_px": observation(summary.target_frame_margins_at_start_px, _margins),
        "whole_active_sensor_image_circle": {
            "minimum_margin_mm": observation(circle), "decision": _circle_decision(circle, box),
        },
        "best_focus_plane": observation(summary.best_focus_plane, lambda plane: {
            "normal_camera": list(plane.normal_camera), "offset_mm": plane.offset_mm,
        }),
        "best_focus_target_intersection": observation(summary.best_focus_intersection_at_start, _intersection),
        **grid,
        "features": features,
        "assembly_decision": assembly,
    }
