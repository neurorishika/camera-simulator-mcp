"""Deterministic affine geometry for the shared development fixture cases."""

from fractions import Fraction
from math import inf, nextafter

from camera_simulator_mcp.geometry_contract import (
    BoundedExtremum,
    Crop,
    DomainEvaluation,
    DomainQuery,
    FrameMargins,
    GeometrySummary,
    Interval,
    Known,
    MountDiagnostics,
    Observation,
    PointEvaluation,
    Projection,
    Sensor,
    Unavailable,
    Vec2,
    Witness,
)

UNMAPPED = Unavailable("invalid_mapping", "Point is outside the chart or exposure.")
NO_CIRCLE = Unavailable("missing_input", "Image-circle reference geometry is absent.")
NO_DEFOCUS = Unavailable("not_applicable", "Ideal telecentric model reports a working range.")
NO_MOUNT = Unavailable("missing_input", "Nominal mount dimensions are absent.")
NO_BOUND = Unavailable("bound_unavailable", "The fixture stub cannot bound uncertainty.")
NO_FOCUS = Unavailable("not_applicable", "The fixture has no best-focus plane.")
BUDGET_EXHAUSTED = Unavailable("limit_reached", "The remaining bound-operation budget is exhausted.")


def known(value):
    return Known(value, "diagnostic")


def enclosure(value: Fraction) -> Interval:
    approximate = float(value)
    lower = approximate
    upper = approximate
    if approximate > value:
        lower = nextafter(approximate, -inf)
    if approximate < value:
        upper = nextafter(approximate, inf)
    return Interval(lower, upper)


class FixtureGeometry:
    """The fixture has a centered telecentric chart translating along target u."""

    def __init__(self, request: dict):
        exposure = request["exposure"]
        self.duration = exposure["duration_s"]
        self.velocity_x, velocity_y = exposure["velocity_target_mm_per_s"]
        if velocity_y != 0 or request["optics"]["mode"] != "telecentric":
            raise ValueError("This stub accepts the shared affine telecentric fixture only.")
        self._summary = GeometrySummary(
            mode="telecentric",
            sensor=Sensor((10, 8), 0.01, Crop((2, 1), (5, 6))),
            target_size_mm=(4.0, 4.0),
            exposure_duration_s=self.duration,
            mount=MountDiagnostics(
                NO_MOUNT, NO_MOUNT, NO_MOUNT, NO_MOUNT,
                NO_MOUNT, NO_MOUNT, NO_MOUNT, NO_MOUNT,
            ),
            constraints=(),
            distortion_applied=known(False),
            front_lens_proxy_paths=(),
            image_circle_active_sensor_minimum_margin_mm=NO_CIRCLE,
            target_frame_margins_at_start_px=known(FrameMargins(-1, -2, -1, -1)),
            best_focus_plane=NO_FOCUS,
            best_focus_intersection_at_start=NO_FOCUS,
            field_of_view_at_start_target_plane_mm=known((2.5, 3.0)),
        )

    @property
    def summary(self) -> GeometrySummary:
        return self._summary

    def _in_chart(self, target_mm: Vec2, time_s: float) -> bool:
        u, v = target_mm
        return -2 <= u <= 2 and -2 <= v <= 2 and 0 <= time_s <= self.duration

    def _frame_margin(self, target_mm: Vec2, time_s: float) -> Fraction:
        u, v = map(Fraction, target_mm)
        active_u = Fraction(5, 2) + 2 * (u + Fraction(self.velocity_x) * Fraction(time_s))
        active_v = Fraction(5, 2) + 2 * v
        return min(
            active_u + Fraction(1, 2), Fraction(9, 2) - active_u,
            active_v + Fraction(1, 2), Fraction(11, 2) - active_v,
        )

    def evaluate_point(self, target_mm: Vec2, time_s: float) -> PointEvaluation:
        if not self._in_chart(target_mm, time_s):
            return PointEvaluation(
                target_mm, time_s, UNMAPPED, UNMAPPED, NO_CIRCLE, UNMAPPED, NO_DEFOCUS,
            )
        u, v = target_mm
        full_px = (4.5 + 2 * (u + self.velocity_x * time_s), 3.5 + 2 * v)
        active_px = (full_px[0] - 2, full_px[1] - 1)
        projection = Projection(full_px, active_px, known(((2.0, 0.0), (0.0, 2.0))))
        return PointEvaluation(
            target_mm, time_s, known(projection), known(float(self._frame_margin(target_mm, time_s))),
            NO_CIRCLE, known(2.0), NO_DEFOCUS,
        )

    def sensor_to_target(self, full_px: Vec2, time_s: float) -> Observation[Vec2]:
        u, v = full_px
        target_mm = ((u - 4.5) / 2 - self.velocity_x * time_s, (v - 3.5) / 2)
        return known(target_mm) if self._in_chart(target_mm, time_s) else UNMAPPED

    def evaluate_domain(self, query: DomainQuery) -> DomainEvaluation:
        segment = query.segment
        interval = query.exposure_s
        endpoints = (segment.start_target_mm, segment.end_target_mm)
        times = (interval.minimum, interval.maximum)
        if query.uncertainty:
            return DomainEvaluation(NO_BOUND, NO_CIRCLE, NO_BOUND, NO_BOUND, NO_DEFOCUS, NO_BOUND)
        corners = [(point, time) for point in endpoints for time in times]
        if not all(self._in_chart(point, time) for point, time in corners):
            return DomainEvaluation(UNMAPPED, NO_CIRCLE, UNMAPPED, UNMAPPED, NO_DEFOCUS, UNMAPPED)
        if query.bound_operation_budget < 4:
            return DomainEvaluation(
                BUDGET_EXHAUSTED, NO_CIRCLE, BUDGET_EXHAUSTED, BUDGET_EXHAUSTED, NO_DEFOCUS,
                BUDGET_EXHAUSTED,
            )
        # Every signed distance to a crop edge is affine in segment position and time.
        # Minimize the pointwise minimum of those four affine functions at the corners.
        point, time = min(corners, key=lambda corner: self._frame_margin(*corner))
        margin = self._frame_margin(point, time)
        margin_enclosure = enclosure(margin)
        frame = BoundedExtremum(
            margin_enclosure,
            "diagnostic",
            (Witness(point, time, float(margin), enclosure=margin_enclosure),) if query.sample_budget else (),
        )
        smear_px = 2 * abs(Fraction(self.velocity_x)) * (Fraction(times[1]) - Fraction(times[0]))
        smear_enclosure = enclosure(smear_px)
        smear = BoundedExtremum(
            smear_enclosure,
            "diagnostic",
            (Witness(endpoints[0], times[0], float(smear_px), other_time_s=times[1],
                     enclosure=smear_enclosure),) if query.sample_budget > 1 else (),
        )
        scale = BoundedExtremum(Interval(2, 2), "diagnostic")
        return DomainEvaluation(
            frame, NO_CIRCLE, scale, scale, NO_DEFOCUS, smear,
            samples_used=len(frame.samples) + len(smear.samples), bound_operations_used=4,
        )
