"""Deterministic diagnostic PNG previews driven by prepared geometry.

Integer full-sensor coordinates are pixel centers. Target texture edges map to
physical chart edges; uploaded intensities use bilinear pixel-center sampling.
Known negative image-circle margins mask illumination. Telecentric working
range is a coverage diagnostic.

For nonzero motion and exposure, average equally spaced midpoint snapshots
in the normalized 8-bit intensity domain. For zero motion or duration, use
only t=0. The requested maximum motion sample count is a ceiling; reduce it
when necessary to respect the pixel-time budget.

Where the geometry supplies a defocus diameter, locally average the sharp
snapshot over a centered square whose diagonal equals that diameter. This is
a destination-driven box approximation using the geometric major chord.
The preview clips the box to the active frame and keeps unmapped pixels dark.
A missing diameter leaves the projected sample sharp. This approximation
does not model the orientation of an oblique pupil, energy redistribution at
the chart silhouette, or the wave-optical point spread function.

The optional overlay is a separate t=0 sample map at the native active-frame
size. A white dot indicates verified visibility and a bench-verified
diameter that meets the supplied focus tolerance. A gray diagonal cross
indicates a qualified failure. A lighter gray plus indicates an
unqualified or unavailable focus or visibility result. It is a
sample display. Lower intensities take precedence where glyphs overlap.
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from math import floor, isfinite, sqrt
from typing import Mapping

import numpy as np
from PIL import Image

from .geometry_contract import Known, PointEvaluator, ReasonCode, Unavailable, Vec2
from .image_input import ImageLimitReached, RenderInputError, decode_monochrome

MAX_ACTIVE_PIXELS = 4_194_304
MAX_MOTION_SAMPLES = 32
MAX_PIXEL_TIMES = 33_554_432
_MAX_OVERLAY_POINTS = 128 * 128
_IMAGE_KEYS = ("active_frame_png", "native_crop_png", "focus_overlay_png")
_BOUNDS_EPSILON = 1e-12


@dataclass(frozen=True, slots=True)
class RenderedImage:
    content_id: str
    png: bytes


@dataclass(frozen=True, slots=True)
class RenderResult:
    metadata: dict
    images: tuple[RenderedImage, ...]


class _UnsupportedMapping(Exception):
    def __init__(self, reason: Unavailable):
        self.reason = reason


def _unavailable(code: ReasonCode, detail: str) -> dict:
    return {"state": "unavailable", "reason": {"code": code, "detail": detail}}


def _format_image(
    pixels: np.ndarray,
    origin: tuple[int, int],
    content_id: str,
    request: Mapping,
    *,
    motion_sample_count: int | None = None,
    uses_circle: bool = False,
) -> tuple[dict, RenderedImage]:
    measurement_groups = {"camera", "optics", "target", "reference", "mount", "candidate_configuration"}
    measurement_groups.add("coverage" if motion_sample_count is None else "exposure")
    if uses_circle:
        measurement_groups.add("image_circle")
    records = [
        record for record in request.get("provenance", ())
        if record["path"].split("/", 2)[1] in measurement_groups
    ]
    metadata = {
        "state": "available",
        "value": {
            "size_px": list(reversed(pixels.shape)),
            "origin_full_px": list(origin),
            "media_type": "image/png",
            "content_id": content_id,
        },
        "validation": "diagnostic",
        "provenance_paths": [record["path"] for record in records],
        "assumption_paths": [record["path"] for record in records if record["kind"] == "assumed"],
    }
    if motion_sample_count is None:
        metadata["value"]["focus_grid_time_s"] = 0
    else:
        metadata["value"]["motion_sample_count"] = motion_sample_count
    with BytesIO() as buffer, Image.fromarray(pixels) as image:
        image.save(buffer, format="PNG")
        return metadata, RenderedImage(content_id, buffer.getvalue())


def _times(request: Mapping, pixel_count: int, duration: float) -> tuple[float, ...]:
    maximum = request["render"]["max_motion_samples"]
    if type(maximum) is not int or not 1 <= maximum <= MAX_MOTION_SAMPLES:
        raise RenderInputError(
            "/render/max_motion_samples", "out_of_bounds", "Select between 1 and 32 motion samples.",
        )
    if duration == 0 or not any(request["exposure"]["velocity_target_mm_per_s"]):
        return (0.0,)
    count = min(maximum, MAX_PIXEL_TIMES // pixel_count)
    return tuple(duration * ((index + 0.5) / count) for index in range(count))


def _intensity(pattern: str, texture: np.ndarray | None, u: float, v: float) -> float:
    if texture is not None:
        height, width = texture.shape
        x = min(width - 1, max(0.0, u * width - 0.5))
        y = min(height - 1, max(0.0, v * height - 0.5))
        i, j = floor(x), floor(y)
        i1, j1 = min(i + 1, width - 1), min(j + 1, height - 1)
        dx, dy = x - i, y - j
        top = (1 - dx) * texture[j, i] + dx * texture[j, i1]
        bottom = (1 - dx) * texture[j1, i] + dx * texture[j1, i1]
        return float((1 - dy) * top + dy * bottom)
    if pattern == "edge":
        return 255 if u >= 0.5 else 0
    if pattern == "checkerboard":
        col, row = min(floor(u * 8), 7), min(floor(v * 8), 7)
        return 255 if (col + row) % 2 == 0 else 0
    # An asymmetric field of crosshairs distinguishes a rotated or mirrored view.
    for x, y, intensity in ((0.25, 0.25, 255), (0.75, 0.25, 196),
                            (0.25, 0.75, 140), (0.75, 0.75, 94), (0.5, 0.5, 255)):
        dx, dy = abs(u - x), abs(v - y)
        if max(dx, dy) <= 0.10 and min(dx, dy) <= 0.02:
            return intensity
    return 20


def _integral_at(integral: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Integral of the piecewise-constant pixel cells up to edge coordinates x, y."""
    i, j = x.astype(np.intp), y.astype(np.intp)
    i1 = np.minimum(i + 1, integral.shape[1] - 1)
    j1 = np.minimum(j + 1, integral.shape[0] - 1)
    dx, dy = x - i, y - j
    top = integral[j, i] + dx * (integral[j, i1] - integral[j, i])
    bottom = integral[j1, i] + dx * (integral[j1, i1] - integral[j1, i])
    return top + dy * (bottom - top)


def _apply_defocus(sharp: np.ndarray, diameters: np.ndarray) -> np.ndarray:
    # An inscribed square no wider than one pixel averages the source cell exactly.
    if not np.any(diameters > sqrt(2)):
        return sharp
    height, width = sharp.shape
    integral = np.zeros((height + 1, width + 1), dtype=np.float64)
    np.cumsum(sharp, axis=0, out=integral[1:, 1:])
    np.cumsum(integral[1:, 1:], axis=1, out=integral[1:, 1:])
    # Work in rows so the indexing temporaries never grow with active-frame area.
    for row, diameter in enumerate(diameters):
        cols = np.flatnonzero(diameter > sqrt(2))
        radius = diameter[cols] * (0.5 / sqrt(2))
        x0 = np.maximum(0, cols + 0.5 - radius)
        x1 = np.minimum(width, cols + 0.5 + radius)
        y0 = np.maximum(0, row + 0.5 - radius)
        y1 = np.minimum(height, row + 0.5 + radius)
        total = (
            _integral_at(integral, x1, y1) - _integral_at(integral, x0, y1)
            - _integral_at(integral, x1, y0) + _integral_at(integral, x0, y0)
        )
        sharp[row, cols] = total / ((x1 - x0) * (y1 - y0))
    return sharp


def _snapshot(
    geometry: PointEvaluator,
    origin: tuple[int, int],
    size: tuple[int, int],
    target_size: Vec2,
    time: float,
    pattern: str,
    texture: np.ndarray | None,
) -> tuple[np.ndarray, bool]:
    left, top = origin
    width, height = size
    target_width, target_height = target_size
    sharp = np.zeros((height, width), dtype=np.float32)
    diameters = np.zeros((height, width), dtype=np.float64)
    uses_circle = False
    inverse_at = geometry.sensor_to_target
    evaluate_at = geometry.evaluate_point
    for row in range(height):
        full_y = float(top + row)
        for col in range(width):
            inverse = inverse_at((float(left + col), full_y), time)
            if isinstance(inverse, Unavailable):
                if inverse.code != "invalid_mapping":
                    raise _UnsupportedMapping(inverse)
                continue
            target_u, target_v = inverse.value
            u, v = target_u / target_width + 0.5, target_v / target_height + 0.5
            if not (-_BOUNDS_EPSILON <= u <= 1 + _BOUNDS_EPSILON
                    and -_BOUNDS_EPSILON <= v <= 1 + _BOUNDS_EPSILON):
                continue
            point = evaluate_at(inverse.value, time)
            if isinstance(point.projection, Unavailable):
                if point.projection.code != "invalid_mapping":
                    raise _UnsupportedMapping(point.projection)
                continue
            circle = point.image_circle_margin_mm
            if isinstance(circle, Known) and isfinite(circle.value):
                uses_circle = True
                if circle.value < 0:
                    continue
            sharp[row, col] = _intensity(pattern, texture, min(1, max(0, u)), min(1, max(0, v)))
            diameter = point.defocus_diameter_px
            if isinstance(diameter, Known) and isfinite(diameter.value) and diameter.value > 0:
                diameters[row, col] = diameter.value
    return _apply_defocus(sharp, diameters), uses_circle


def _focus_overlay(size: tuple[int, int], grid: Mapping, tolerance: float | None) -> np.ndarray | None:
    width, height = size
    samples = grid.get("samples", ())
    pixels = np.zeros((height, width), dtype=np.uint8)
    marked = False
    for sample in samples:
        observation = sample["pixel_active"]
        if observation["state"] != "available":
            continue
        u, v = observation["value"]
        if not (-0.5 <= u <= width - 0.5 and -0.5 <= v <= height - 0.5):
            continue
        col, row = min(width - 1, floor(u + 0.5)), min(height - 1, floor(v + 0.5))
        visibility = sample["visibility"]
        proven = visibility.get("basis") == "conservative_proof"
        proven_visible = proven and visibility["state"] == "pass"
        proven_outside = proven and visibility["state"] == "fail"
        diameter = sample["defocus_diameter_px"]
        qualified_focus = (
            proven_visible and tolerance is not None and diameter["state"] == "available"
            and diameter.get("validation") == "bench_verified"
        )
        if proven_outside or (qualified_focus and diameter["value"] > tolerance):
            offsets = ((0, 0), (-1, -1), (1, -1), (-1, 1), (1, 1))
            intensity = 112
        elif qualified_focus:
            offsets = ((0, 0),)
            intensity = 255
        else:
            offsets = ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1))
            intensity = 176
        for dx, dy in offsets:
            if 0 <= col + dx < width and 0 <= row + dy < height:
                existing = pixels[row + dy, col + dx]
                pixels[row + dy, col + dx] = min(existing, intensity) if existing else intensity
        marked = True
    return pixels if marked else None


def _native_crop(render: Mapping, size: tuple[int, int]) -> tuple[int, int, int, int] | None:
    crop = render.get("native_crop")
    if crop is None:
        return None
    x, y = crop["origin_px"]
    width, height = crop["size_px"]
    if x < 0 or y < 0 or width < 1 or height < 1 or x + width > size[0] or y + height > size[1]:
        raise RenderInputError("/render/native_crop", "out_of_bounds", "Native crop must fit the active frame.")
    return x, y, width, height


def render_images(
    geometry: PointEvaluator,
    normalized_request: Mapping,
    serialized_focus_grid: Mapping | None = None,
) -> RenderResult:
    """Render optional images and return schema-shaped metadata plus ordered PNG bytes."""
    request = normalized_request
    render = request["render"]
    metadata = {key: _unavailable("not_applicable", "Image was not requested.") for key in _IMAGE_KEYS}
    if render["mode"] == "data_only":
        return RenderResult(metadata, ())

    summary = geometry.summary
    origin = summary.sensor.active_crop.origin_full_px
    size = summary.sensor.active_crop.size_px
    crop = _native_crop(render, size)
    requested_keys = ["active_frame_png"]
    if crop is not None:
        requested_keys.append("native_crop_png")
    if render["focus_overlay"]:
        requested_keys.append("focus_overlay_png")
    pixel_count = size[0] * size[1]
    if pixel_count > MAX_ACTIVE_PIXELS:
        for key in requested_keys:
            metadata[key] = _unavailable("limit_reached", "Active frame exceeds 4,194,304 rendered pixels.")
        return RenderResult(metadata, ())

    times = _times(request, pixel_count, summary.exposure_duration_s)
    appearance = request["target"]["appearance"]
    texture = None
    images = []
    primary_reason = None
    try:
        if appearance["kind"] == "image":
            texture = decode_monochrome(appearance)
        combined = np.zeros((size[1], size[0]), dtype=np.float64)
        uses_circle = False
        for time in times:
            snapshot, snapshot_uses_circle = _snapshot(
                geometry, origin, size, summary.target_size_mm, time, appearance.get("pattern", ""), texture,
            )
            combined += snapshot
            uses_circle |= snapshot_uses_circle
        pixels = np.clip(np.rint(combined / len(times)), 0, 255).astype(np.uint8)
    except ImageLimitReached as exc:
        primary_reason = _unavailable("limit_reached", str(exc))
    except _UnsupportedMapping as exc:
        primary_reason = _unavailable(exc.reason.code, exc.reason.detail)

    if primary_reason is None:
        metadata["active_frame_png"], image = _format_image(
            pixels, origin, "active_frame", request, motion_sample_count=len(times), uses_circle=uses_circle,
        )
        images.append(image)
        if crop is not None:
            x, y, width, height = crop
            metadata["native_crop_png"], image = _format_image(
                pixels[y:y + height, x:x + width], (origin[0] + x, origin[1] + y),
                "native_crop", request, motion_sample_count=len(times), uses_circle=uses_circle,
            )
            images.append(image)
    else:
        metadata["active_frame_png"] = primary_reason
        if crop is not None:
            metadata["native_crop_png"] = primary_reason

    if render["focus_overlay"]:
        if serialized_focus_grid is None or serialized_focus_grid.get("time_s") != 0:
            metadata["focus_overlay_png"] = _unavailable("missing_input", "A t=0 numeric focus grid is required.")
        elif len(serialized_focus_grid.get("samples", ())) > _MAX_OVERLAY_POINTS:
            metadata["focus_overlay_png"] = _unavailable("limit_reached", "Focus grid exceeds 16,384 points.")
        else:
            coverage = request["coverage"]
            tolerance = coverage.get("maximum_defocus_diameter_px")
            overlay = _focus_overlay(size, serialized_focus_grid, tolerance)
            if overlay is None:
                reason = next((
                    sample["pixel_active"]["reason"]
                    for sample in serialized_focus_grid.get("samples", ())
                    if sample["pixel_active"]["state"] == "unavailable"
                    and sample["pixel_active"]["reason"]["code"] != "invalid_mapping"
                ), {"code": "no_visible_target", "detail": "No focus grid points map into the active frame."})
                metadata["focus_overlay_png"] = _unavailable(reason["code"], reason["detail"])
            else:
                metadata["focus_overlay_png"], image = _format_image(
                    overlay, origin, "focus_overlay", request, uses_circle=coverage["require_image_circle"],
                )
                images.append(image)
    return RenderResult(metadata, tuple(images))
