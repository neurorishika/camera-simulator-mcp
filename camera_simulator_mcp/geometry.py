"""Prepare the optical geometry used by metrics, rendering, and direct callers."""

from __future__ import annotations

from fractions import Fraction
from math import hypot, isclose, isfinite
from typing import Any, Mapping

import numpy as np

from .geometry_contract import (
    ConstraintEvaluation, Crop, DomainQuery, FocusIntersection, FocusPlane, FrameMargins,
    Geometry, GeometrySummary, Known, PointEvaluation, Projection, Sensor, Unavailable,
    Vec2,
)
from .geometry_domain import ExactAffine, evaluate_domain
from .geometry_mount import (
    GeometryInputError, NO_REFERENCE, Registration, applicability, axial_change, mount_diagnostics,
)
from .geometry_projective import make_bounded_projection
from .geometry_projection import (
    Lens, ProjectionModel, distortion_is_injective, finite, pair, rational, rotation_xyz, vectors_tuple,
)


NO_CIRCLE = Unavailable("missing_input", "Image-circle reference geometry is incomplete.")
NO_RANGE = Unavailable("not_applicable", "This mode has no declared telecentric working range.")
NO_FOCUS = Unavailable("not_applicable", "This mode does not model geometric defocus.")
NO_APERTURE = Unavailable("missing_input", "Geometric blur requires an applicable f-number.")
NO_MAP = Unavailable("invalid_mapping", "The ray does not have a valid finite chart intersection.")
NO_JACOBIAN = Unavailable("invalid_mapping", "The projected coordinates are finite but their derivative is not representable.")
NO_INVERSE = Unavailable("bound_unavailable", "A unique chart inverse could not be verified.")
NO_BOUND = Unavailable("bound_unavailable", "A conservative enclosure is unavailable for this geometry.")
DISABLED = Unavailable("capability_disabled", "Centered prescription requires a documented, qualified optical stack.")
FLOAT_EPS = np.finfo(float).eps


def prepare_geometry(request: Mapping[str, Any]) -> Geometry:
    """Build an isolated evaluator from a structurally validated v1 request."""
    return _PreparedGeometry(request)


def _get_physical_lens(model, path, request, change):
    anchor = model["anchor"]
    configured = applicability(
        anchor, request["reference"]["configuration"], request["candidate_configuration"]
    )
    if configured is not None:
        return configured
    if isinstance(change, Unavailable):
        return change
    anchor_configuration = anchor["applicability"]["configuration"]
    candidate_configuration = request["candidate_configuration"]
    if any(anchor_configuration[key] != candidate_configuration[key]
           for key in ("optical_train_id", "focus_setting_id")):
        return Unavailable("configuration_mismatch", "The physical anchor describes a different optical train or focus setting.")

    f = anchor["effective_focal_length_mm"]
    front_offset = anchor.get("front_lens_from_principal_plane_mm")
    v_ref = anchor.get("rear_principal_distance_mm")
    exact_f = Fraction(f)
    exact_v_ref = Fraction(v_ref) if v_ref is not None else None
    focus = anchor.get("focus_distance")
    if focus is not None:
        u_or_total = Fraction(focus["value_mm"])
        reference = focus["reference"]
        if reference == "front_lens":
            if front_offset is None:
                return NO_REFERENCE
            u_or_total += Fraction(front_offset)
        if reference == "sensor":
            if u_or_total < 4*exact_f:
                raise GeometryInputError(path + "/anchor/focus_distance", "The sensor-referenced focus distance has no positive real conjugates.")
            if v_ref is None:
                if u_or_total != 4*exact_f:
                    return Unavailable("missing_reference_baseline", "The sensor-referenced focus distance does not identify one conjugate branch.")
                v_ref = 2*f
                exact_v_ref = 2*exact_f
            u_or_total -= exact_v_ref
        if u_or_total <= exact_f:
            raise GeometryInputError(path + "/anchor/focus_distance", "The focus distance must describe a real object conjugate beyond the focal point.")
        expected = exact_f * u_or_total / (u_or_total - exact_f)
        if v_ref is None:
            exact_v_ref = expected
        elif not isclose(v_ref, float(expected), rel_tol=1e-9, abs_tol=1e-9):
            raise GeometryInputError(path + "/anchor/rear_principal_distance_mm", "The supplied conjugates disagree with effective focal length.")
    if exact_v_ref is None:
        return NO_REFERENCE
    settings = model["spacing"]
    exact_change = (Fraction(settings["added_mm"]) if settings["kind"] == "explicit_net_change"
                    else Fraction(change))
    exact_v = exact_v_ref + exact_change
    candidate_v = float(exact_v)
    if candidate_v <= 0 or not isfinite(candidate_v):
        raise GeometryInputError(path + "/spacing", "Candidate rear principal point must lie at a finite positive distance from the sensor.")
    pose = model["lens_pose"]
    if pose["pivot"] != "effective_principal_point":
        raise GeometryInputError(path + "/lens_pose/pivot", "An effective principal-point pivot is required.")
    return Lens(
        np.array((*pose["shift_xy_mm"], candidate_v)),
        rotation_xyz((*pose["tilt_xy_rad"], 0)),
        f, model.get("f_number"), front_offset, exact_v,
    )


def _plane_z(position, xy, lens):
    reference = position["reference"]
    if reference == "sensor":
        return position["value_mm"]
    if not isinstance(lens, Lens):
        return NO_REFERENCE
    distance = position["value_mm"]
    if reference == "front_lens":
        if lens.front_offset is None:
            return NO_REFERENCE
        distance += lens.front_offset
    normal = lens.normal
    if normal[2] <= 32 * FLOAT_EPS:
        return Unavailable("invalid_mapping", "The requested signed distance cannot resolve the target along camera Z.")
    result = lens.center[2] + (distance - normal[:2] @ (xy - lens.center[:2])) / normal[2]
    return float(result) if isfinite(result) else NO_MAP


def _scale(definition, sensor):
    if definition["kind"] == "magnification":
        return definition["value"] / sensor.pixel_pitch_mm
    axis = 0 if definition["axis"] == "horizontal" else 1
    return sensor.full_size_px[axis] / definition["extent_mm"]


class _PreparedGeometry:
    def __init__(self, request):
        self._records = tuple((entry["path"], entry["kind"]) for entry in request["provenance"])
        camera = request["camera"]
        full_size = tuple(camera["full_size_px"])
        crop = camera.get("active_crop")
        self.sensor = Sensor(
            full_size, camera["pixel_pitch_mm"],
            Crop(tuple(crop["origin_px"]), tuple(crop["size_px"])) if crop else Crop((0, 0), full_size),
        )
        full_center = (np.array(full_size) - 1) / 2
        pitch = self.sensor.pixel_pitch_mm
        exposure, target = request["exposure"], request["target"]
        self.duration = exposure["duration_s"]
        self.velocity = np.array(exposure["velocity_target_mm_per_s"])
        self.size = tuple(target["size_mm"])
        self.basis = rotation_xyz(target["rotation_xyz_rad"])[:, :2]
        self.parallel_chart = bool(np.all(self.basis[2] == 0))
        self.chart_corners = tuple((x, y) for x in (-self.size[0]/2, self.size[0]/2)
                                   for y in (-self.size[1]/2, self.size[1]/2))
        self.window = None
        self.exact_affine = None
        self.exact_warped = None
        self.bounded_projective = None
        self.lens = None
        self.no_defocus = NO_FOCUS
        self.camera_center_px = full_center
        axes = np.eye(3)
        optics = request["optics"]
        mode = optics["mode"]
        candidate = Registration.from_input(request.get("mount", {}))
        reference = Registration.from_input(request["reference"].get("mount", {}))
        ref_configuration = request["reference"]["configuration"]
        candidate_configuration = request["candidate_configuration"]
        self._registration_conflicts_with_identity = (
            candidate.error is not None and reference.error is not None
            and candidate.error != reference.error
            and all(ref_configuration[key] == candidate_configuration[key]
                    for key in ("optical_train_id", "focus_setting_id", "spacing_setting_id"))
        )
        model = optics if mode == "conventional_physical" else optics.get("physical_blur_model")
        physical_path = "/optics" if mode == "conventional_physical" else "/optics/physical_blur_model"
        change = axial_change(request, model, physical_path, candidate, reference)
        physical = _get_physical_lens(model, physical_path, request, change) if model else None
        self.center_z = _plane_z(
            target["position_z"], np.asarray(target["position_xy_camera_mm"]), physical
        )
        self.origin = np.array((*target["position_xy_camera_mm"],
                               0 if isinstance(self.center_z, Unavailable) else self.center_z))
        current = request["candidate_configuration"]

        distortion_applied = self.observe(False, "/optics")
        self.model_failure = None
        self.physical_projection = mode == "conventional_physical"
        affine_scale_parts = None
        if mode == "conventional_physical":
            if isinstance(physical, Unavailable):
                self.model_failure = physical
            elif isinstance(self.center_z, Unavailable):
                self.model_failure = self.center_z
            else:
                self.lens = physical
                self.projection = ProjectionModel(
                    full_center - physical.center[:2] / pitch,
                    np.full(2, physical.center[2] / pitch), physical.center, axes,
                )
                if optics.get("reference_scale_check"):
                    self._check_reference_scale(optics["reference_scale_check"], current)
        elif mode == "calibrated":
            self.model_failure = self._setting_data_reason(optics, current)
            if self.model_failure is None and isinstance(self.center_z, Unavailable):
                self.model_failure = self.center_z
            if self.model_failure is not None:
                distortion_applied = self.model_failure
            else:
                intrinsics = optics["intrinsics"]
                coefficients = optics.get("distortion")
                coefficients = (
                    tuple(coefficients[key] for key in ("k1", "k2", "k3", "p1", "p2"))
                    if coefficients is not None else None
                )
                distortion_applied = self.observe(coefficients is not None, "/optics")
                self.projection = ProjectionModel(
                    np.array((intrinsics["cx_px"], intrinsics["cy_px"])),
                    np.array((intrinsics["fx_px"], intrinsics["fy_px"])),
                    np.array(optics["projection_center_camera_mm"]),
                    rotation_xyz(optics["camera_to_calibration_euler_xyz_rad"]),
                    coefficients if coefficients and any(coefficients) else None,
                )
                self._calibrated_physical_lens(physical, model)
        elif mode == "telecentric":
            self.model_failure = self._setting_data_reason(optics, current)
            ranges = optics["working_range_sensor_z_mm"]
            self.window = (ranges["minimum"], ranges["maximum"])
            if self.window[0] > self.window[1]:
                raise GeometryInputError("/optics/working_range_sensor_z_mm", "Working range bounds must be ordered.")
            if self.model_failure is None and isinstance(self.center_z, Unavailable):
                self.model_failure = self.center_z
            affine_scale_parts = (optics["magnification"], pitch)
            self.projection = ProjectionModel(
                np.array(optics["full_sensor_center_px"]), np.full(2, optics["magnification"] / pitch)
            )
        elif mode == "reference_plane":
            framing = optics["framing"]
            self.model_failure = self._setting_data_reason(framing, current)
            if self.model_failure is None:
                self.model_failure = self._reference_plane_reason(framing, target)
            definition = framing["scale"]
            scale = _scale(definition, self.sensor)
            self.projection = ProjectionModel(np.array(framing["full_sensor_center_px"]), np.full(2, scale))
            if definition["kind"] == "magnification":
                affine_scale_parts = (definition["value"], pitch)
            else:
                axis = 0 if definition["axis"] == "horizontal" else 1
                affine_scale_parts = (full_size[axis], definition["extent_mm"])
        else:
            self.model_failure = DISABLED
            distortion_applied = DISABLED

        if self.model_failure is None:
            if not finite(self.projection.scale) or np.any(self.projection.scale <= 0):
                raise GeometryInputError("/optics", "Projected scale must be finite and positive.")
            self.exact_affine = self._exact_projection(mode, target, affine_scale_parts, optics)
            if mode == "calibrated" and self.projection.distortion is not None:
                self.exact_warped = self._exact_warped_parameters(target, optics)
            if self.exact_affine is None:
                self.bounded_projective = make_bounded_projection(self, mode, optics, target)

        self.inverse_radius = self._distortion_inverse_radius()
        self.inverse_is_degenerate = self._inverse_is_degenerate()
        self.circle = self._prepare_circle(request.get("image_circle", {}), current)
        focus_plane, intersection = self._focus_results()
        constraints = self._constraints(request.get("constraints", ()), model, physical_path, candidate, change)
        proxy_paths = []
        if isinstance(physical, Lens) and model["anchor"].get("focus_distance", {}).get("reference") == "front_lens_proxy":
            proxy_paths.append(physical_path + "/anchor/focus_distance")
        if (
            target["position_z"]["reference"] == "front_lens_proxy"
            and (not isinstance(self.center_z, Unavailable) or mode == "reference_plane" and self.model_failure is None)
        ):
            proxy_paths.append("/target/position_z")
        self._summary = GeometrySummary(
            mode=mode, sensor=self.sensor, target_size_mm=self.size,
            exposure_duration_s=self.duration,
            mount=mount_diagnostics(candidate, reference, change, self.observe, physical_path),
            constraints=constraints, distortion_applied=distortion_applied,
            front_lens_proxy_paths=tuple(proxy_paths),
            image_circle_active_sensor_minimum_margin_mm=self._whole_sensor_circle_margin(),
            target_frame_margins_at_start_px=self._whole_chart_frame_margins(),
            best_focus_plane=focus_plane, best_focus_intersection_at_start=intersection,
            field_of_view_at_start_target_plane_mm=self._fov(),
        )

    @property
    def summary(self):
        return self._summary

    def observe(self, value, *inputs, validation="diagnostic"):
        dependencies = tuple(
            (path, kind) for path, kind in self._records
            if any(path == prefix or path.startswith(prefix + "/") or prefix.startswith(path + "/")
                   for prefix in inputs)
        )
        return Known(value, validation, tuple(path for path, _ in dependencies),
                     tuple(path for path, kind in dependencies if kind == "assumed"))

    def _setting_data_reason(self, data, current):
        reason = applicability(data, current)
        if reason is None and self._registration_conflicts_with_identity:
            return Unavailable(
                "configuration_mismatch",
                "The supplied mount registration changed despite the same declared spacing identity.",
            )
        return reason

    def _exact_projection(self, mode, target, affine_scale_parts, optics):
        if tuple(target["rotation_xyz_rad"]) != (0, 0, 0):
            return None
        scene_x, scene_y = map(Fraction, target["position_xy_camera_mm"])
        if affine_scale_parts is not None:
            scale = Fraction(affine_scale_parts[0]) / Fraction(affine_scale_parts[1])
            cx, cy = map(rational, self.projection.center)
            return ExactAffine((cx + scale*scene_x, cy + scale*scene_y), (scale, scale))
        if target["position_z"]["reference"] != "sensor":
            return None
        scene_z = Fraction(target["position_z"]["value_mm"])
        pitch = Fraction(self.sensor.pixel_pitch_mm)
        if mode == "conventional_physical":
            if tuple(optics["lens_pose"]["tilt_xy_rad"]) != (0, 0):
                return None
            lens_x, lens_y = map(Fraction, optics["lens_pose"]["shift_xy_mm"])
            lens_z = self.lens.separation_exact
            depth = scene_z - lens_z
            if depth <= Fraction(self.lens.focal_length):
                return None
            full_x, full_y = (Fraction(n-1, 2) for n in self.sensor.full_size_px)
            scale = lens_z / (pitch * depth)
            offset = (full_x - lens_x / pitch + scale * (scene_x - lens_x),
                      full_y - lens_y / pitch + scale * (scene_y - lens_y))
            diameter = self._exact_unposed_defocus(scene_z)
            return ExactAffine(offset, (scale, scale), diameter)
        if mode == "calibrated" and self.projection.distortion is None:
            if tuple(optics["camera_to_calibration_euler_xyz_rad"]) != (0, 0, 0):
                return None
            lens_x, lens_y, lens_z = map(Fraction, optics["projection_center_camera_mm"])
            depth = scene_z - lens_z
            if depth <= 0:
                return None
            intrinsic = optics["intrinsics"]
            scales = (Fraction(intrinsic["fx_px"]) / depth, Fraction(intrinsic["fy_px"]) / depth)
            offset = (Fraction(intrinsic["cx_px"]) + scales[0] * (scene_x - lens_x),
                      Fraction(intrinsic["cy_px"]) + scales[1] * (scene_y - lens_y))
            return ExactAffine(offset, scales, self._exact_unposed_defocus(scene_z))
        return None

    def _exact_warped_parameters(self, target, optics):
        if (
            tuple(target["rotation_xyz_rad"]) != (0, 0, 0)
            or tuple(optics["camera_to_calibration_euler_xyz_rad"]) != (0, 0, 0)
            or target["position_z"]["reference"] != "sensor"
        ):
            return None
        camera_x, camera_y, camera_z = map(Fraction, optics["projection_center_camera_mm"])
        depth = Fraction(target["position_z"]["value_mm"]) - camera_z
        if depth <= 0:
            return None
        chart_x, chart_y = map(Fraction, target["position_xy_camera_mm"])
        return depth, chart_x-camera_x, chart_y-camera_y

    def _exact_warped_margin(self, point, time):
        depth, base_x, base_y = self.exact_warped
        u, v = map(Fraction, point)
        vx, vy = map(rational, self.velocity)
        t = Fraction(time)
        x, y = (base_x + u + vx*t) / depth, (base_y + v + vy*t) / depth
        k1, k2, k3, p1, p2 = map(rational, self.projection.distortion)
        r2 = x*x + y*y
        radial = 1 + r2*(k1 + r2*(k2 + r2*k3))
        xd = x*radial + 2*p1*x*y + p2*(r2 + 2*x*x)
        yd = y*radial + p1*(r2 + 2*y*y) + 2*p2*x*y
        cx, cy = map(rational, self.projection.center)
        fx, fy = map(rational, self.projection.scale)
        crop_x, crop_y = self.sensor.active_crop.origin_full_px
        width, height = self.sensor.active_crop.size_px
        x, y = cx + fx*xd - crop_x, cy + fy*yd - crop_y
        half = Fraction(1, 2)
        return min(x + half, width-half-x, y + half, height-half-y)

    def _exact_unposed_defocus(self, scene_z):
        if self.lens is None or self.lens.f_number is None:
            return None
        image_depth = self.lens.separation_exact
        focal_length = Fraction(self.lens.focal_length)
        object_depth = scene_z - image_depth
        if object_depth <= focal_length:
            return None
        conjugate = focal_length * object_depth / (object_depth - focal_length)
        return (focal_length / Fraction(self.lens.f_number)
                * abs(1 - image_depth / conjugate) / Fraction(self.sensor.pixel_pitch_mm))

    def _check_reference_scale(self, framing, current):
        if self._setting_data_reason(framing, current) is not None:
            return
        plane_z = _plane_z(framing["at_distance"], np.asarray((0.0, 0.0)), self.lens)
        if isinstance(plane_z, Unavailable) or plane_z <= self.lens.center[2]:
            raise GeometryInputError("/optics/reference_scale_check/at_distance", "Reference scale does not resolve to a plane in front of the modeled lens.")
        if framing["at_distance"]["reference"] != "sensor" and np.any(self.lens.normal[:2] != 0):
            raise GeometryInputError("/optics/reference_scale_check/at_distance", "A lens-tilted reference plane has no uniform physical scale.")
        result = self.projection.forward(np.array((0, 0, plane_z)), np.eye(3)[:, :2])
        center, jac = result
        if not isclose(float(jac[0, 0]), _scale(framing["scale"], self.sensor), rel_tol=1e-8, abs_tol=1e-8):
            raise GeometryInputError("/optics/reference_scale_check/scale", "Applicable reference scale disagrees with physical projection.")
        if not np.allclose(center, framing["full_sensor_center_px"], rtol=0, atol=1e-8):
            raise GeometryInputError("/optics/reference_scale_check/full_sensor_center_px", "Applicable reference center disagrees with physical projection.")

    def _reference_plane_reason(self, framing, target):
        at_distance, target_distance = framing["at_distance"], target["position_z"]
        exactly_same_observed_plane = at_distance == target_distance
        if not self.parallel_chart or not exactly_same_observed_plane:
            return Unavailable("unsupported_combination", "Reference scale is available only on its stated parallel target plane and distance datum.")
        return None

    def _calibrated_physical_lens(self, physical, model):
        if model is None:
            self.no_defocus = Unavailable("missing_input", "Calibrated defocus requires a compatible physical blur model.")
            return
        if isinstance(physical, Unavailable):
            self.no_defocus = physical
            return
        expected_scale = physical.center[2] / self.sensor.pixel_pitch_mm
        same_rays = (
            self.projection.distortion is None
            and np.array_equal(physical.center, self.projection.origin)
            and np.array_equal(physical.normal, (0, 0, 1))
            and np.array_equal(physical.center[:2], (0, 0))
            and np.array_equal(self.projection.camera_to_projection, np.eye(3))
        )
        if same_rays:
            discrepancies = []
            for t in (0, self.duration):
                for point in self.chart_corners:
                    normalized = self.projection.normalized(self._world(point, t))
                    if normalized is None:
                        break
                    coords, depth = normalized
                    discrepancies.append(hypot(*(
                        self.projection.center - self.camera_center_px
                        + (self.projection.scale - expected_scale) * coords
                    )))
            if len(discrepancies) == 8 and max(discrepancies) <= min(model["max_projection_difference_px"], 1e-9):
                self.lens = physical
                return
        self.no_defocus = Unavailable("unsupported_combination", "Calibrated and physical rays have no verified common centered undistorted mapping.")

    def _world(self, chart_point, time_s):
        return self.origin + self.basis @ (np.asarray(chart_point) + self.velocity * time_s)

    def _distortion_inverse_radius(self):
        if self.model_failure is not None or self.projection.distortion is None:
            return None
        # At positive depth an undistorted pinhole maps the swept convex chart
        # inside the convex hull of its projected space-time vertices.
        corners = [self.projection.normalized(self._world(point, time_s))
                   for point in self.chart_corners for time_s in (0, self.duration)]
        if any(corner is None for corner in corners):
            return None
        radius = max(hypot(*corner[0]) for corner in corners)
        # The enclosing disk has room for numerical inverse steps near a vertex.
        radius = max(1e-12, radius * 1.125)
        if distortion_is_injective(self.projection.distortion, radius):
            return radius
        return None

    def _inverse_is_degenerate(self):
        if self.model_failure is not None:
            return False
        normal = np.cross(self.basis[:, 0], self.basis[:, 1])
        if self.projection.origin is None:
            return abs(normal[2]) <= 32 * FLOAT_EPS
        relative = self.origin - self.projection.origin
        return abs(float(normal @ relative)) <= 32 * FLOAT_EPS * np.linalg.norm(relative)

    def _in_chart(self, target_mm, time_s):
        return (0 <= time_s <= self.duration and
                all(-size/2 <= value <= size/2 for value, size in zip(target_mm, self.size, strict=True)))

    def _forward(self, point):
        if self.physical_projection and self.lens.object_distance(point) <= self.lens.focal_length:
            return None
        return self.projection.forward(point, self.basis)

    def _edge_margins(self, active_px):
        u, v = active_px
        w, h = self.sensor.active_crop.size_px
        return (u + 0.5, w - 0.5 - u, v + 0.5, h - 0.5 - v)

    def evaluate_point(self, target_mm: Vec2, time_s: float) -> PointEvaluation:
        failure = self.model_failure
        if failure is None and not self._in_chart(target_mm, time_s):
            failure = NO_MAP
        if failure is not None:
            return PointEvaluation(target_mm, time_s, failure, failure,
                                   self.circle if isinstance(self.circle, Unavailable) else failure,
                                   NO_RANGE if self.window is None else failure, failure)
        point = self._world(target_mm, time_s)
        projected = self._forward(point)
        if projected is None or not finite(projected[0]):
            return PointEvaluation(target_mm, time_s, NO_MAP, NO_MAP,
                                   self.circle if isinstance(self.circle, Unavailable) else NO_MAP,
                                   self._range_margin(point), NO_MAP)
        full_px, jac = projected
        active_px = full_px - self.sensor.active_crop.origin_full_px
        mapping_inputs = ("/optics", "/camera", "/target", "/exposure", "/mount", "/reference/mount")
        jacobian = self.observe(vectors_tuple(jac), *mapping_inputs) if finite(jac) else NO_JACOBIAN
        diameter = self.no_defocus
        if self.lens is not None:
            if self.lens.f_number is None:
                diameter = NO_APERTURE
            else:
                calculated = self.lens.diameter_px(point, self.sensor.pixel_pitch_mm)
                diameter = (self.observe(calculated, "/optics", "/camera", "/target", "/exposure",
                                         "/mount", "/reference/mount", validation="unvalidated")
                            if calculated is not None else NO_MAP)
        return PointEvaluation(
            target_mm, time_s,
            self.observe(Projection(pair(full_px), pair(active_px), jacobian), *mapping_inputs),
            self.observe(float(min(self._edge_margins(active_px))), *mapping_inputs),
            self._circle_margin(full_px), self._range_margin(point), diameter,
        )

    def _range_margin(self, point):
        if self.window is None:
            return NO_RANGE
        low, high = self.window
        return self.observe(float(min(point[2] - low, high - point[2])), "/optics", "/target", "/exposure")

    def _intersect_target(self, full_px, time_s):
        ray = self.projection.sensor_ray(full_px, self.inverse_radius)
        if ray is None:
            return None
        origin, direction = ray
        target_normal = np.cross(self.basis[:, 0], self.basis[:, 1])
        scene_origin = self._world((0, 0), time_s)
        denominator = target_normal @ direction
        if abs(denominator) <= 32 * FLOAT_EPS * np.linalg.norm(direction):
            return None
        travel = (target_normal @ (scene_origin - origin)) / denominator
        if self.projection.origin is not None and travel <= 0:
            return None
        scene_point = origin + travel * direction
        chart = self.basis.T @ (scene_point - scene_origin)
        if not finite(chart) or self.physical_projection and self.lens.object_distance(scene_point) <= self.lens.focal_length:
            return None
        return chart

    def sensor_to_target(self, full_px: Vec2, time_s: float):
        if self.model_failure is not None:
            return self.model_failure
        if self.inverse_is_degenerate or self.projection.distortion is not None and self.inverse_radius is None:
            return NO_INVERSE
        if not 0 <= time_s <= self.duration or not finite(full_px):
            return NO_MAP
        chart = self._intersect_target(full_px, time_s)
        if chart is None or not self._in_chart(chart, time_s):
            return NO_MAP
        return self.observe(pair(chart), "/optics", "/camera", "/target", "/exposure", "/mount", "/reference/mount")

    def _prepare_circle(self, definition, configuration):
        if not all(key in definition for key in ("center_camera_mm", "normal_camera", "sensor_mapping")):
            return NO_CIRCLE
        stale = self._setting_data_reason(definition, configuration)
        if stale is not None:
            return stale
        center = np.array(definition["center_camera_mm"])
        normal = np.array(definition["normal_camera"])
        norm = float(np.linalg.norm(normal))
        if not 0 < norm < float("inf"):
            raise GeometryInputError("/image_circle/normal_camera", "Image-circle plane normal must be finite and nonzero.")
        normal = normal / norm
        mapping = definition["sensor_mapping"]
        if mapping["kind"] == "coplanar":
            if not np.array_equal(normal[:2], (0, 0)) or center[2] != 0:
                raise GeometryInputError("/image_circle/sensor_mapping", "A coplanar circle must lie in the physical sensor plane.")
            origin, matrix = np.zeros(3), np.eye(3)[:, :2]
        else:
            stale = applicability(mapping, configuration)
            if stale is not None:
                return stale
            origin = np.array(mapping["sensor_origin_camera_mm"])
            matrix = np.column_stack((mapping["camera_mm_per_sensor_x_mm"], mapping["camera_mm_per_sensor_y_mm"]))
            if (
                not isclose(float(normal @ (origin - center)), 0, rel_tol=0, abs_tol=1e-9)
                or not np.allclose(normal @ matrix, 0, rtol=0, atol=1e-9)
                or np.linalg.matrix_rank(matrix) != 2
            ):
                raise GeometryInputError("/image_circle/sensor_mapping", "The affine mapping must span the stated image-circle plane.")
        return definition["diameter_mm"] / 2, center, origin, matrix

    def _circle_margin(self, full_px):
        if isinstance(self.circle, Unavailable):
            return self.circle
        radius, center, origin, matrix = self.circle
        physical_xy = (self.camera_center_px - full_px) * self.sensor.pixel_pitch_mm
        mapped = origin + matrix @ physical_xy
        margin = radius - float(np.linalg.norm(mapped - center))
        if not isfinite(margin):
            return NO_MAP
        return self.observe(margin, "/image_circle", "/camera", "/optics", "/target", "/exposure",
                            "/mount", "/reference/mount")

    def _active_corners_full(self):
        x, y = self.sensor.active_crop.origin_full_px
        w, h = self.sensor.active_crop.size_px
        return ((x - .5, y - .5), (x + w - .5, y - .5),
                (x - .5, y + h - .5), (x + w - .5, y + h - .5))

    def _whole_sensor_circle_margin(self):
        if isinstance(self.circle, Unavailable):
            return self.circle
        margins = [self._circle_margin(point) for point in self._active_corners_full()]
        if any(isinstance(margin, Unavailable) for margin in margins):
            return NO_MAP
        return self.observe(min(margin.value for margin in margins), "/image_circle", "/camera")

    def _whole_chart_frame_margins(self):
        if self.model_failure is not None:
            return self.model_failure
        if self.projection.distortion is not None:
            return NO_BOUND
        projections = [self._forward(self._world(point, 0)) for point in self.chart_corners]
        if any(point is None or not finite(point[0]) for point in projections):
            return NO_MAP
        # Without distortion and with positive denominators, every in-chart
        # projected coordinate is in the convex hull of the projected corners.
        edges = [self._edge_margins(point[0] - self.sensor.active_crop.origin_full_px)
                 for point in projections]
        return self.observe(FrameMargins(*(min(values) for values in zip(*edges, strict=True))),
                            "/optics", "/camera", "/target", "/mount", "/reference/mount")

    def _focus_results(self):
        if self.model_failure is not None:
            return self.model_failure, self.model_failure
        if self.lens is None:
            return self.no_defocus, self.no_defocus
        plane = self.lens.focus_plane()
        if plane is None:
            unavailable = Unavailable("invalid_mapping", "The lens has no finite best-focus plane.")
            return unavailable, unavailable
        normal, offset = plane
        focus = FocusPlane(tuple(map(float, normal)), offset)
        du, dv = normal @ self.basis
        constant = normal @ self.origin + offset
        absolute_error = 64 * FLOAT_EPS * max(1, abs(offset), float(np.linalg.norm(self.origin)))
        corners = self.chart_corners
        values = [du*u + dv*v + constant for u, v in corners]
        if max(map(abs, values)) <= absolute_error:
            intersection = FocusIntersection("coincident")
        else:
            cut = [point for point, value in zip(corners, values, strict=True)
                   if abs(value) <= absolute_error]
            for index_a, index_b in ((0, 1), (0, 2), (1, 3), (2, 3)):
                a, b = values[index_a], values[index_b]
                if a < -absolute_error and b > absolute_error or a > absolute_error and b < -absolute_error:
                    t = a / (a - b)
                    point_a, point_b = np.array(corners[index_a]), np.array(corners[index_b])
                    cut.append(pair(point_a + t * (point_b - point_a)))
            if not cut:
                intersection = FocusIntersection("none")
            elif len(cut) == 1:
                intersection = FocusIntersection("point", tuple(cut))
            else:
                cut.sort()
                intersection = FocusIntersection("segment", (cut[0], cut[-1]))
        return (
            self.observe(focus, "/optics", "/mount", "/reference/mount", validation="unvalidated"),
            self.observe(intersection, "/optics", "/mount", "/reference/mount", "/target", validation="unvalidated"),
        )

    def _fov(self):
        """Return the camera-X/Y extent of the active image on the target plane."""
        if self.model_failure is not None:
            return self.model_failure
        if not self.parallel_chart or self.projection.distortion is not None:
            return Unavailable("unsupported_combination", "Field of view requires a supported parallel target plane.")
        intersections = [self._intersect_target(point, 0) for point in self._active_corners_full()]
        if any(point is None for point in intersections):
            return NO_MAP
        # A target rolled in its own plane must not change the camera's
        # horizontal and vertical FOV. Derive the extents in camera axes.
        camera_xy = np.array(intersections) @ self.basis[:2].T
        extent = np.max(camera_xy, axis=0) - np.min(camera_xy, axis=0)
        if not finite(extent):
            return NO_MAP
        return self.observe(pair(extent), "/optics", "/camera", "/target", "/mount", "/reference/mount")

    def _constraints(self, requests, physical, physical_path, candidate, change):
        pose = physical["lens_pose"] if physical else None
        outcomes = []
        for request in requests:
            quantity = request["quantity"]
            if quantity == "installed_spacing_mm":
                observed = self.observe(float(candidate.installed), "/mount") if candidate.installed is not None else NO_REFERENCE
            elif quantity == "net_axial_change_mm":
                observed = change if isinstance(change, Unavailable) else self.observe(float(change), physical_path, "/mount", "/reference/mount")
            elif quantity == "target_center_sensor_z_mm":
                observed = (self.center_z if isinstance(self.center_z, Unavailable)
                            else self.observe(self.center_z, "/target", physical_path, "/mount", "/reference/mount"))
            elif pose is None:
                observed = Unavailable("missing_input", "A lens pose has not been declared.")
            else:
                axis = 0 if "_x_" in quantity else 1
                values = pose["shift_xy_mm"] if "shift" in quantity else pose["tilt_xy_rad"]
                observed = self.observe(values[axis], physical_path + "/lens_pose")
            allowed = request["allowed"]
            if allowed["minimum"] > allowed["maximum"]:
                raise GeometryInputError("/constraints", "Constraint bounds must be ordered.")
            if isinstance(observed, Unavailable):
                status = "unknown"
            else:
                status = "met" if allowed["minimum"] <= observed.value <= allowed["maximum"] else "exceeded"
            outcomes.append(ConstraintEvaluation(request["id"], request["required"], status, observed))
        return tuple(outcomes)

    def evaluate_domain(self, query: DomainQuery):
        return evaluate_domain(self, query)
