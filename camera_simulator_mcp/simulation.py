"""Direct call interface shared by the MCP tool and numerical integration tests."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .validation import InputIssue, InvalidRequest, validate_request, validate_response

VERSION = "1.0"
FRAMES = {
    "camera": "physical_sensor_center_x_right_y_down_z_scene",
    "image": "upright_full_sensor_integer_pixel_centers",
    "crop": "full_sensor_top_left_pixel_center_offset",
    "target": "chart_center_u_right_v_down",
    "time": "seconds_since_exposure_start",
}
UNITS = {"length": "mm", "time": "s", "angle": "rad", "image": "px", "directional_scale": "px/mm"}

CENTERED_PRESCRIPTION_ENABLED = False
QUANTITATIVE_DEFOCUS_DECISIONS_ENABLED = False


@dataclass(frozen=True, slots=True)
class SimulationImage:
    content_id: str
    png: bytes


@dataclass(frozen=True, slots=True)
class SimulationResult:
    structured: dict[str, Any]
    images: tuple[SimulationImage, ...] = ()


def error_result(*issues: InputIssue) -> SimulationResult:
    response = {"schema_version": VERSION, "status": "error", "errors": [issue.as_dict() for issue in issues]}
    validate_response(response)
    return SimulationResult(response)


def _decision_scope(request):
    parameters = [
        {"path": record["path"], "bounds": record["bounds"]}
        for record in request["provenance"]
        if "bounds" in record
    ]
    if parameters:
        return {"kind": "uncertainty_box", "parameters": parameters}
    return {"kind": "single_configuration"}


def _assert_release_capabilities(result: dict[str, Any]) -> None:
    if not QUANTITATIVE_DEFOCUS_DECISIONS_ENABLED:
        focus_decisions = [
            *(feature["maximum_defocus_decision"] for feature in result["features"]),
            result["whole_target_focus_decision"],
        ]
        if any(decision["state"] in {"pass", "fail"} for decision in focus_decisions):
            raise RuntimeError("Quantitative defocus decisions require a bench-qualified envelope.")
    if result["model"] == "centered_prescription" and not CENTERED_PRESCRIPTION_ENABLED:
        if (result["render"]["active_frame_png"]["state"] == "available"
                or result["best_focus_plane"]["state"] == "available"
                or result["field_of_view_at_target_plane_mm"]["state"] == "available"):
            raise RuntimeError("Centered prescription is disabled pending its release gate.")


def _check_images(metadata: dict, images: tuple[SimulationImage, ...]) -> None:
    ordered_ids = tuple(
        metadata[key]["value"]["content_id"]
        for key in ("active_frame_png", "native_crop_png", "focus_overlay_png")
        if metadata[key]["state"] == "available"
    )
    if ordered_ids != tuple(image.content_id for image in images) or len(set(ordered_ids)) != len(ordered_ids):
        raise RuntimeError("PNG content and render metadata are out of order.")
    if any(not image.png.startswith(b"\x89PNG\r\n\x1a\n") for image in images):
        raise RuntimeError("Renderer returned invalid PNG content.")


def simulate_assembly(payload: Mapping[str, Any] | str | bytes) -> SimulationResult:
    """Validate and evaluate one assembly. Numeric results are MCP-independent."""
    try:
        request = validate_request(payload)
    except InvalidRequest as exc:
        return error_result(*exc.issues)

    from .geometry import GeometryInputError, prepare_geometry
    from .metrics import evaluate_metrics
    from .rendering import RenderInputError, render_images

    try:
        geometry = prepare_geometry(request)
        metrics = evaluate_metrics(request, geometry)
        rendered = render_images(geometry, request, metrics["focus_grid"])
    except (GeometryInputError, RenderInputError) as exc:
        return error_result(InputIssue(exc.path, exc.code, str(exc)))

    result = {
        "model": request["optics"]["mode"],
        "configuration": request["candidate_configuration"],
        "reference": request["reference"],
        "frames": FRAMES.copy(),
        "units": UNITS.copy(),
        "provenance": request["provenance"],
        "decision_scope": _decision_scope(request),
        **metrics,
        "render": rendered.metadata,
    }
    response = {"schema_version": VERSION, "status": "ok", "result": result}
    images = tuple(SimulationImage(image.content_id, image.png) for image in rendered.images)
    validate_response(response)
    _assert_release_capabilities(result)
    _check_images(rendered.metadata, images)
    return SimulationResult(response, images)
