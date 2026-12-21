"""Shared Phase 0 interfaces for prepared, stateless geometry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Generic, Literal, Protocol, TypeAlias, TypeVar

Vec2: TypeAlias = tuple[float, float]
Vec3: TypeAlias = tuple[float, float, float]
Matrix2: TypeAlias = tuple[Vec2, Vec2]
T = TypeVar("T")

ReasonCode: TypeAlias = Literal[
    "missing_input", "not_applicable", "configuration_unverified", "configuration_mismatch",
    "unsupported_combination", "capability_disabled", "invalid_mapping",
    "limit_reached", "bound_unavailable", "counterexample",
    "joint_feasibility_unproven", "required_constraint_exceeded",
    "required_constraint_unknown", "outside_verified_envelope",
    "tolerance_not_supplied", "no_visible_target", "missing_reference_baseline",
]
Quality: TypeAlias = Literal["bench_verified", "unvalidated", "diagnostic"]
GeometryMode: TypeAlias = Literal[
    "conventional_physical", "calibrated", "reference_plane", "telecentric",
    "centered_prescription",
]


@dataclass(frozen=True, slots=True)
class Known(Generic[T]):
    value: T
    validation: Quality
    provenance_paths: tuple[str, ...] = ()
    assumption_paths: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Unavailable:
    code: ReasonCode
    detail: str


Observation: TypeAlias = Known[T] | Unavailable


@dataclass(frozen=True, slots=True)
class Interval:
    """Closed interval. A proof enclosure must be rounded outwards."""

    minimum: float
    maximum: float


@dataclass(frozen=True, slots=True)
class ParameterInterval:
    path: str
    bounds: Interval


@dataclass(frozen=True, slots=True)
class ParameterValue:
    path: str
    value: float


@dataclass(frozen=True, slots=True)
class Crop:
    origin_full_px: tuple[int, int]
    size_px: tuple[int, int]


@dataclass(frozen=True, slots=True)
class Sensor:
    full_size_px: tuple[int, int]
    pixel_pitch_mm: float
    active_crop: Crop


@dataclass(frozen=True, slots=True)
class Projection:
    full_px: Vec2
    active_px: Vec2
    # Rows are derivatives of displayed pixel U/V with respect to target u/v in mm.
    jacobian_px_per_mm: Observation[Matrix2]


@dataclass(frozen=True, slots=True)
class PointEvaluation:
    target_mm: Vec2
    time_s: float
    projection: Observation[Projection]
    active_frame_margin_px: Observation[float]
    image_circle_margin_mm: Observation[float]
    working_range_margin_mm: Observation[float]
    defocus_diameter_px: Observation[float]


@dataclass(frozen=True, slots=True)
class Segment:
    start_target_mm: Vec2
    end_target_mm: Vec2


@dataclass(frozen=True, slots=True)
class DomainQuery:
    """Distinct in-chart endpoints and a sorted time interval within the exposure."""

    segment: Segment
    exposure_s: Interval
    uncertainty: tuple[ParameterInterval, ...] = ()
    sample_budget: int = 0
    bound_operation_budget: int = 0


@dataclass(frozen=True, slots=True)
class Witness:
    target_mm: Vec2
    time_s: float
    value: float
    parameters: tuple[ParameterValue, ...] = ()
    # Path diameter uses a pair of exposure times for the same target point.
    other_time_s: float | None = None
    # For sampled values this can be absent. To support a proof the
    # implementation supplies an outward enclosure for the evaluated value.
    enclosure: Interval | None = None


@dataclass(frozen=True, slots=True)
class BoundedExtremum:
    """Encloses each allowed configuration's own spatial/temporal extremum."""

    extremum_interval: Interval
    validation: Quality
    samples: tuple[Witness, ...] = ()
    provenance_paths: tuple[str, ...] = ()
    assumption_paths: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SampledExtremum:
    samples: tuple[Witness, ...]
    reason: Unavailable
    validation: Quality
    provenance_paths: tuple[str, ...] = ()
    assumption_paths: tuple[str, ...] = ()


Extremum: TypeAlias = BoundedExtremum | SampledExtremum | Unavailable


@dataclass(frozen=True, slots=True)
class InvalidMappingWitness:
    target_mm: Vec2
    time_s: float
    parameters: tuple[ParameterValue, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class DomainEvaluation:
    active_frame_minimum_margin_px: Extremum
    image_circle_minimum_margin_mm: Extremum
    working_range_minimum_margin_mm: Extremum
    minimum_directional_scale_px_per_mm: Extremum
    maximum_defocus_diameter_px: Extremum
    maximum_motion_smear_px: Extremum
    invalid_mapping_witnesses: tuple[InvalidMappingWitness, ...] = ()
    samples_used: int = 0
    bound_operations_used: int = 0


@dataclass(frozen=True, slots=True)
class FrameMargins:
    left_px: float
    right_px: float
    top_px: float
    bottom_px: float


@dataclass(frozen=True, slots=True)
class FocusPlane:
    # Plane equation: normal_camera dot point_camera_mm + offset_mm = 0.
    normal_camera: Vec3
    offset_mm: float


@dataclass(frozen=True, slots=True)
class FocusIntersection:
    kind: Literal["none", "coincident", "point", "segment"]
    # Empty for none/coincident, one target point for point, two for segment.
    points_target_mm: tuple[Vec2, ...] = ()


@dataclass(frozen=True, slots=True)
class MountDiagnostics:
    nominal_thread_match: Observation[bool]
    camera_nominal_flange_mm: Observation[float]
    lens_nominal_flange_requirement_mm: Observation[float]
    installed_spacing_mm: Observation[float]
    actual_nominal_flange_mm: Observation[float]
    registration_error_mm: Observation[float]
    reference_registration_error_mm: Observation[float]
    applied_axial_change_mm: Observation[float]


@dataclass(frozen=True, slots=True)
class ConstraintEvaluation:
    id: str
    required: bool
    status: Literal["met", "exceeded", "unknown"]
    # A stable unit follows from the named constraint quantity in the request.
    value: Observation[float]


@dataclass(frozen=True, slots=True)
class GeometrySummary:
    mode: GeometryMode
    sensor: Sensor
    target_size_mm: Vec2
    exposure_duration_s: float
    mount: MountDiagnostics
    constraints: tuple[ConstraintEvaluation, ...]
    distortion_applied: Observation[bool]
    front_lens_proxy_paths: tuple[str, ...]
    image_circle_active_sensor_minimum_margin_mm: Observation[float]
    target_frame_margins_at_start_px: Observation[FrameMargins]
    best_focus_plane: Observation[FocusPlane]
    best_focus_intersection_at_start: Observation[FocusIntersection]
    field_of_view_at_start_target_plane_mm: Observation[Vec2]


class PointEvaluator(Protocol):
    """Project finite chart points with clipping reported separately."""

    @property
    def summary(self) -> GeometrySummary: ...

    def evaluate_point(self, target_mm: Vec2, time_s: float) -> PointEvaluation: ...

    def sensor_to_target(self, full_px: Vec2, time_s: float) -> Observation[Vec2]:
        """Return the unique valid point on the finite chart at a full-sensor pixel."""
        ...


class DomainEvaluator(Protocol):
    def evaluate_domain(self, query: DomainQuery) -> DomainEvaluation: ...


class Geometry(PointEvaluator, DomainEvaluator, Protocol):
    """Prepared geometry for a normalized assembly at one nominal setting."""
