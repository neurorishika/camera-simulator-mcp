"""Rational interval bounds for undistorted, fixed-setting chart projection."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from math import factorial

from .geometry_projection import rational


@dataclass(frozen=True)
class Range:
    lo: Fraction
    hi: Fraction

    @classmethod
    def point(cls, value):
        exact = rational(value)
        return cls(exact, exact)

    @classmethod
    def hull(cls, values):
        return cls(min(value.lo for value in values), max(value.hi for value in values))

    def __add__(self, other):
        return Range(self.lo + other.lo, self.hi + other.hi)

    def __neg__(self):
        return Range(-self.hi, -self.lo)

    def __sub__(self, other):
        return self + (-other)

    def __mul__(self, other):
        endpoints = (self.lo * other.lo, self.lo * other.hi,
                     self.hi * other.lo, self.hi * other.hi)
        return Range(min(endpoints), max(endpoints))

    def __truediv__(self, other):
        if other.lo <= 0 <= other.hi:
            raise ZeroDivisionError("Interval divisor crosses zero.")
        return self * Range(1 / other.hi, 1 / other.lo)

    def square(self):
        low = 0 if self.lo <= 0 <= self.hi else min(self.lo**2, self.hi**2)
        return Range(low, max(self.lo**2, self.hi**2))


def _sin_cos(angle):
    x = rational(angle)
    bounds = []
    for order in (1, 0):
        terms = tuple((-1)**i * x**(2*i + order) / factorial(2*i + order) for i in range(9))
        total = sum(terms)
        next_term = -x**(18 + order) / factorial(18 + order)
        # On |x| <= 1 the successive Taylor terms alternate and decrease.
        bounds.append(Range(min(total, total + next_term), max(total, total + next_term)))
    return tuple(bounds)


def bounded_rotation(angles):
    if any(abs(angle) > 1 for angle in angles):
        return None
    (sx, cx), (sy, cy), (sz, cz) = map(_sin_cos, angles)
    return (
        (cz*cy, cz*sy*sx - sz*cx, cz*sy*cx + sz*sx),
        (sz*cy, sz*sy*sx + cz*cx, sz*sy*cx - cz*sx),
        (-sy, cy*sx, cy*cx),
    )


def _dot(left, right):
    a, b, c = (x*y for x, y in zip(left, right, strict=True))
    return a+b+c


@dataclass(frozen=True)
class BoundedProjective:
    """Homogeneous sensor projection over fixed chart pose and exposure."""

    target_origin: tuple
    target_rotation: tuple
    projection_origin: tuple
    projection_rotation: tuple
    projection_scale: tuple
    projection_center: tuple
    is_affine: bool = False
    lens_normal: tuple | None = None
    focal_length: Range | None = None

    def world_vector(self, point):
        u, v = point
        return tuple(row[0]*u + row[1]*v for row in self.target_rotation)

    def coordinates(self, point, time, velocity):
        time = Range.point(time)
        material = tuple(Range.point(p) + Range.point(v)*time
                         for p, v in zip(point, velocity, strict=True))
        offset = self.world_vector(material)
        world = tuple(base+value for base, value in zip(self.target_origin, offset, strict=True))
        relative = tuple(value-base for value, base in zip(world, self.projection_origin, strict=True))
        if self.is_affine:
            return (*world[:2], Range.point(1)), None, world[2]
        projected = tuple(_dot(row, relative) for row in self.projection_rotation)
        lens_depth = _dot(self.lens_normal, relative) if self.lens_normal is not None else None
        return projected, lens_depth, world[2]

    def coordinate_vector(self, delta):
        offset = self.world_vector(tuple(map(Range.point, delta)))
        if self.is_affine:
            return (*offset[:2], Range.point(0))
        return tuple(_dot(row, offset) for row in self.projection_rotation)

    def prepare_domain(self, endpoints, times, velocity):
        locations = [(point, time) for point in endpoints for time in times]
        coordinates = [self.coordinates(point, time, velocity) for point, time in locations]
        for location, (projected, lens_depth, _) in zip(locations, coordinates, strict=True):
            if (projected[2].hi <= 0 or
                    lens_depth is not None and lens_depth.hi <= self.focal_length.lo):
                return None, location
        if any(projected[2].lo <= 0 or (lens_depth is not None and lens_depth.lo <= self.focal_length.hi)
               for projected, lens_depth, _ in coordinates):
            return None, None
        return tuple(zip(locations, coordinates, strict=True)), None

    def full_pixel(self, projective):
        depth = projective[2]
        return tuple(offset + scale*coordinate/depth for offset, scale, coordinate in zip(
            self.projection_center, self.projection_scale, projective[:2], strict=True,
        ))

    def directional_square(self, coordinates, delta):
        step = self.coordinate_vector(delta)
        whole = tuple(Range.hull(bounds) for bounds in zip(*coordinates, strict=True))
        derivative = tuple(
            scale * (change*whole[2] - current*step[2]) / whole[2].square()
            for scale, change, current in zip(self.projection_scale, step[:2], whole[:2], strict=True)
        )
        norm_square = Range.point(sum(component**2 for component in delta))
        return (derivative[0].square() + derivative[1].square()) / norm_square

    def smear_square(self, coordinates, times, velocity):
        elapsed = rational(times[1]) - rational(times[0])
        step = self.coordinate_vector(tuple(rational(v)*elapsed for v in velocity))
        initial = tuple(Range.hull(bounds) for bounds in zip(coordinates[0], coordinates[2], strict=True))
        final_depth = Range.hull((coordinates[1][2], coordinates[3][2]))
        displacement = tuple(
            scale * (change*initial[2] - old*step[2]) / (initial[2]*final_depth)
            for scale, change, old in zip(self.projection_scale, step[:2], initial[:2], strict=True)
        )
        return displacement[0].square() + displacement[1].square()


def make_bounded_projection(geometry, mode, optics, target):
    if target["position_z"]["reference"] != "sensor" and geometry.exact_affine is None:
        return None
    target_rotation = bounded_rotation(target["rotation_xyz_rad"])
    if target_rotation is None or geometry.projection.distortion is not None:
        return None
    target_origin = tuple(map(Range.point, (*target["position_xy_camera_mm"], geometry.origin[2])))
    if geometry.projection.origin is None:
        if mode == "telecentric":
            scale = Fraction(optics["magnification"]) / Fraction(geometry.sensor.pixel_pitch_mm)
        else:
            scale_input = optics["framing"]["scale"]
            if scale_input["kind"] == "magnification":
                scale = Fraction(scale_input["value"]) / Fraction(geometry.sensor.pixel_pitch_mm)
            else:
                axis = 0 if scale_input["axis"] == "horizontal" else 1
                scale = Fraction(geometry.sensor.full_size_px[axis]) / Fraction(scale_input["extent_mm"])
        return BoundedProjective(
            target_origin, target_rotation, (Range.point(0),)*3, (),
            (Range.point(scale),)*2, tuple(map(Range.point, geometry.projection.center)),
            is_affine=True,
        )
    if mode == "conventional_physical":
        pose = optics["lens_pose"]
        lens_attitude = bounded_rotation((*pose["tilt_xy_rad"], 0))
        if lens_attitude is None:
            return None
        x, y = map(Fraction, pose["shift_xy_mm"])
        z = geometry.lens.separation_exact
        p = Fraction(geometry.sensor.pixel_pitch_mm)
        w, h = geometry.sensor.full_size_px
        return BoundedProjective(
            target_origin, target_rotation, tuple(map(Range.point, (x, y, z))),
            bounded_rotation((0, 0, 0)), (Range.point(z/p),)*2,
            (Range.point(Fraction(w-1, 2) - x/p), Range.point(Fraction(h-1, 2) - y/p)),
            lens_normal=tuple(row[2] for row in lens_attitude),
            focal_length=Range.point(geometry.lens.focal_length),
        )
    rotation = bounded_rotation(optics["camera_to_calibration_euler_xyz_rad"])
    if rotation is None:
        return None
    return BoundedProjective(
        target_origin, target_rotation, tuple(map(Range.point, geometry.projection.origin)),
        rotation, tuple(map(Range.point, geometry.projection.scale)),
        tuple(map(Range.point, geometry.projection.center)),
    )
