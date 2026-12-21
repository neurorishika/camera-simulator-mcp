"""Nominal focus-grid estimates and independent conservative target area bounds."""

from dataclasses import replace
from fractions import Fraction
from math import inf, nextafter

from .geometry_contract import BoundedExtremum, DomainQuery, Interval, Known, Segment, Unavailable
from .metrics_decisions import (
    FOCUS_GATE, UNBOUNDED, UNREQUESTED, dependency_records, failed, indeterminate, interval_decision, joint,
    observation, passed, unresolved,
)
from .metrics_features import BOUNDS_LIMIT

ZERO_TIME = Interval(0.0, 0.0)
NEEDS_FOCUS = Unavailable("tolerance_not_supplied", "Supply a maximum defocus diameter to compute focus coverage.")
UNKNOWN_CELLS = Unavailable("bound_unavailable", "Some grid cells cannot be classified at their sampled centers.")
VISIBILITY_PATHS = (
    "/camera", "/optics", "/target/size_mm", "/target/position_xy_camera_mm",
    "/target/position_z", "/target/rotation_xyz_rad",
    "/coverage/require_image_circle", "/coverage/require_working_range",
)


def _grid_visibility(point, boundaries):
    margins = {
        name: getattr(point, field)
        for name, field in boundaries.items()
    }
    visibility = []
    for margin in margins.values():
        if isinstance(margin, Unavailable):
            visibility.append(unresolved(margin, decision=True))
        elif margin.value < 0:
            visibility.append(failed(detail="The grid center falls outside a requested visibility boundary."))
        else:
            visibility.append(passed())
    if isinstance(point.projection, Unavailable):
        visibility.append(unresolved(point.projection, decision=True))
    return joint(visibility), margins


def _grid(geometry, coverage, provenance, box):
    width, height = geometry.summary.target_size_mm
    columns, rows = coverage["focus_grid_size"]
    samples = []
    visible_count = unknown_visibility = good_count = unknown_focus = 0
    blur_reasons = []
    tolerance = coverage.get("maximum_defocus_diameter_px")
    visible_paths, focus_paths = set(VISIBILITY_PATHS), set()
    boundaries = {"active_frame": "active_frame_margin_px"}
    if coverage["require_image_circle"]:
        boundaries["image_circle"] = "image_circle_margin_mm"
        visible_paths.add("/image_circle")
    if coverage["require_working_range"]:
        boundaries["working_range"] = "working_range_margin_mm"
    evaluated = set()

    for row in range(rows):
        for column in range(columns):
            point = geometry.evaluate_point(
                (width * ((column + 0.5) / columns - 0.5), height * ((row + 0.5) / rows - 0.5)), 0.0,
            )
            visibility, margins = _grid_visibility(point, boundaries)
            evaluated.update(name for name, margin in margins.items() if isinstance(margin, Known))
            for margin in [point.projection, *margins.values()]:
                if isinstance(margin, Known):
                    visible_paths.update(margin.provenance_paths)
                    visible_paths.update(margin.assumption_paths)
            visible = visibility["state"] == "pass"
            visible_count += visible
            unknown_visibility += visibility["state"] not in {"pass", "fail"}
            blur = point.defocus_diameter_px
            if tolerance is not None and visibility["state"] != "fail":
                if isinstance(blur, Known):
                    focus_paths.update(blur.provenance_paths)
                    focus_paths.update(blur.assumption_paths)
                if isinstance(blur, Known) and blur.validation == "bench_verified":
                    evaluated.add("focus")
                    if blur.value <= tolerance:
                        good_count += visible
                        unknown_focus += not visible
                else:
                    unknown_focus += 1
                    blur_reasons.append(blur if isinstance(blur, Unavailable) else FOCUS_GATE)
            full = active = point.projection
            if isinstance(point.projection, Known):
                full = replace(point.projection, value=point.projection.value.full_px)
                active = replace(point.projection, value=point.projection.value.active_px)
            if box and visibility["state"] in {"pass", "fail"}:
                nominal = "visible" if visible else "outside a required visibility boundary"
                visibility = indeterminate(
                    "bound_unavailable", f"At the nominal setting, the grid center is {nominal}.",
                )
            samples.append({
                "target_mm": list(point.target_mm), "time_s": 0.0,
                "pixel_full": observation(full, list), "pixel_active": observation(active, list),
                "visibility": visibility, "defocus_diameter_px": observation(blur),
            })

    visible_paths.add("/coverage/focus_grid_size")
    focus_paths |= visible_paths | {"/coverage/maximum_defocus_diameter_px"}

    def ratio(value, paths):
        declared, assumptions = dependency_records(provenance, paths)
        return Known(value, "diagnostic", declared, assumptions)

    total = columns * rows
    visible_estimate = UNKNOWN_CELLS if unknown_visibility else ratio(visible_count / total, visible_paths)
    if tolerance is None:
        whole_focus = visible_focus = NEEDS_FOCUS
    elif unknown_focus:
        whole_focus = visible_focus = blur_reasons[0] if blur_reasons else UNKNOWN_CELLS
    else:
        whole_focus = ratio(good_count / total, focus_paths)
        visible_focus = (
            UNKNOWN_CELLS if unknown_visibility else ratio(good_count / visible_count, focus_paths)
            if visible_count else Unavailable("no_visible_target", "No sampled grid centers are visible.")
        )
    grid = {
        "size": list(coverage["focus_grid_size"]), "time_s": 0.0,
        "ordering": "row_major_from_negative_v_then_negative_u",
        "weighting": "equal_area_target_cell_centers",
        "samples": samples, "coverage_limits_evaluated": [name for name in (*boundaries, "focus") if name in evaluated],
        "visible_fraction_whole_target": observation(visible_estimate),
        "visible_and_in_focus_fraction_whole_target": observation(whole_focus),
        "in_focus_fraction_of_visible": observation(visible_focus),
    }
    return grid


def _visible_area(geometry, coverage, records, box, budget):
    if geometry.summary.mode not in {"telecentric", "reference_plane"} or any(
        item.path.startswith("/target/size_mm/") and item.bounds.minimum != item.bounds.maximum
        for item in box
    ):
        return UNBOUNDED

    width, height = (Fraction(value) for value in geometry.summary.target_size_mm)
    total_area = width * height
    boundaries = ["active_frame_minimum_margin_px"]
    if coverage["require_image_circle"]:
        boundaries.append("image_circle_minimum_margin_mm")
    if coverage["require_working_range"]:
        boundaries.append("working_range_minimum_margin_mm")

    def inward(value, lower_edge):
        approximate = float(value)
        if lower_edge and approximate < value:
            return nextafter(approximate, inf)
        if not lower_edge and approximate > value:
            return nextafter(approximate, -inf)
        return approximate

    def count_cell(cell, depth):
        left, right, top, bottom = cell
        x0, x1, y0, y1 = (inward(value, edge) for value, edge in zip(cell, (True, False, True, False)))
        if x0 >= x1 or y0 >= y1 or not budget.operations:
            return Fraction(0), set(), set()
        # In these modes projection is affine over the prepared valid chart. Each
        # allowed region is convex: an image rectangle, an affine disk pullback,
        # or a telecentric depth slab. The diagonals certify all four vertices.
        # A negative vertex proves nothing about area outside those regions.
        results = []
        for segment in (Segment((x0, y0), (x1, y1)), Segment((x1, y0), (x0, y1))):
            domain = budget.evaluate(geometry, DomainQuery(segment, ZERO_TIME, box, 0, budget.operations))
            results.extend(getattr(domain, key) for key in boundaries)
            if (domain.invalid_mapping_witnesses
                    or not all(isinstance(result, BoundedExtremum) for result in results)):
                return Fraction(0), set(), set()
        provenance = {path for item in results for path in item.provenance_paths}
        assumptions = {path for item in results for path in item.assumption_paths}
        if all(result.extremum_interval.minimum >= 0 for result in results):
            area = (Fraction(x1) - Fraction(x0)) * (Fraction(y1) - Fraction(y0))
            return area, provenance, assumptions
        if not depth:
            return Fraction(0), provenance, assumptions
        cx, cy = (left + right) / 2, (top + bottom) / 2
        area = Fraction(0)
        for subcell in ((left, cx, top, cy), (cx, right, top, cy), (left, cx, cy, bottom), (cx, right, cy, bottom)):
            part, paths, assumed = count_cell(subcell, depth - 1)
            area += part
            provenance.update(paths)
            assumptions.update(assumed)
        return area, provenance, assumptions

    depth = 3 if "minimum_visible_fraction" in coverage else 0
    fraction, provenance, assumptions = count_cell((-width / 2, width / 2, -height / 2, height / 2), depth)
    if not fraction:
        return BOUNDS_LIMIT if not budget.operations else UNBOUNDED
    exact = fraction / total_area
    lower = float(exact)
    if lower > exact:
        lower = nextafter(lower, -inf)
    dependencies = [*VISIBILITY_PATHS, *provenance, *assumptions]
    if coverage["require_image_circle"]:
        dependencies.append("/image_circle")
    if "minimum_visible_fraction" in coverage:
        dependencies.append("/coverage/minimum_visible_fraction")
    declared, assumed = dependency_records(records, dependencies)
    return Known(Interval(lower, 1.0), "diagnostic", declared, assumed)


def _area_decision(bound, threshold, varies):
    if threshold is None:
        return unresolved(UNREQUESTED)
    if varies:
        return unresolved(UNBOUNDED, decision=True)
    if isinstance(bound, Unavailable):
        return unresolved(bound, decision=True)
    return interval_decision(bound.value, threshold, True)


def evaluate_grid(request, geometry, box, budget):
    coverage = request["coverage"]
    grid = _grid(geometry, coverage, request["provenance"], box)
    visible = _visible_area(geometry, coverage, request["provenance"], box, budget)
    # The current geometry interface does not certify bench-qualified defocus
    # over an entire chart cell. Expose point estimates separately.
    focus = NEEDS_FOCUS if "maximum_defocus_diameter_px" not in coverage else UNBOUNDED
    varying = {item.path for item in box if item.bounds.minimum != item.bounds.maximum}
    return {
        "focus_grid": grid,
        "whole_target_visible_fraction_bounds": observation(visible, lambda interval: {
            "minimum": interval.minimum, "maximum": interval.maximum,
        }),
        "whole_target_visible_and_in_focus_fraction_bounds": observation(focus),
        "whole_target_visibility_decision": _area_decision(
            visible, coverage.get("minimum_visible_fraction"), "/coverage/minimum_visible_fraction" in varying,
        ),
        "whole_target_focus_decision": _area_decision(
            focus, coverage.get("minimum_visible_and_in_focus_fraction"),
            "/coverage/minimum_visible_and_in_focus_fraction" in varying,
        ),
    }
