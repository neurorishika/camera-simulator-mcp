"""Projection primitives for effective-lens and calibrated geometry."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from math import cos, hypot, isfinite, sin, sqrt

import numpy as np


def rotation_xyz(angles):
    x, y, z = angles
    sx, sy, sz = sin(x), sin(y), sin(z)
    cx, cy, cz = cos(x), cos(y), cos(z)
    return np.array((
        (cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx),
        (sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx),
        (-sy, cy * sx, cy * cx),
    ))


def rational(value):
    return Fraction(value.item() if isinstance(value, np.generic) else value)


def finite(values):
    return bool(np.all(np.isfinite(values)))


def vectors_tuple(matrix):
    return tuple(tuple(float(value) for value in row) for row in matrix)


def pair(vector):
    return float(vector[0]), float(vector[1])


@dataclass(frozen=True)
class Lens:
    center: np.ndarray
    attitude: np.ndarray
    focal_length: float
    f_number: float | None
    front_offset: float | None
    separation_exact: Fraction

    @property
    def normal(self):
        return self.attitude[:, 2]

    def object_distance(self, point):
        return float(self.normal @ (point - self.center))

    def focus_plane(self):
        normal = self.center[2] * self.normal - np.array((0, 0, self.focal_length))
        offset = -self.center[2] * (self.normal @ self.center)
        norm = float(np.linalg.norm(normal))
        if norm <= 0 or not isfinite(norm):
            return None
        return normal / norm, float(offset / norm)

    def diameter_px(self, point, pitch):
        object_distance = self.object_distance(point)
        if self.f_number is None or object_distance <= self.focal_length:
            return None
        conjugate = self.center - self.focal_length / (object_distance - self.focal_length) * (point - self.center)
        pupil = self.attitude[:, :2] * (self.focal_length / (2 * self.f_number))
        # The image of the disk r·r <= 1 under the sensor intersection
        # is a projective disk. First translate by the chief-ray position.
        denominator = float(conjugate[2] - self.center[2])
        if abs(denominator) <= hypot(*pupil[2]) or self.center[2] <= hypot(*pupil[2]):
            return None
        if conjugate[2] == 0:
            return 0.0
        center_numerator = conjugate[2] * self.center[:2] - conjugate[:2] * self.center[2]
        chief = center_numerator / denominator
        numerator = conjugate[2] * pupil[:2] - np.outer(conjugate[:2], pupil[2])
        matrix = (numerator + np.outer(chief, pupil[2])) / denominator
        w = -pupil[2] / denominator
        gap = 1 - float(w @ w)
        if gap <= 0:
            return None
        # h = r/(1 + w·r) describes an ellipse with this shape matrix.
        shape = (np.eye(2) + np.outer(w, w) / gap) / gap
        footprint = matrix @ shape @ matrix.T
        if not finite(footprint):
            return None
        xx, yy = float(footprint[0, 0]), float(footprint[1, 1])
        largest = (xx + yy + hypot(xx - yy, 2 * float(footprint[0, 1]))) / 2
        diameter = 2 * sqrt(max(0.0, largest)) / pitch
        return diameter if isfinite(diameter) else None


def distortion_map(x, y, coefficients):
    k1, k2, k3, p1, p2 = coefficients
    r2 = x*x + y*y
    radial = 1 + r2 * (k1 + r2 * (k2 + r2 * k3))
    derivative = 2 * (k1 + r2 * (2*k2 + r2 * 3*k3))
    cross = x*y*derivative + 2*p1*x + 2*p2*y
    return (
        np.array((x*radial + 2*p1*x*y + p2*(r2 + 2*x*x),
                  y*radial + p1*(r2 + 2*y*y) + 2*p2*x*y)),
        np.array(((radial + x*x*derivative + 2*p1*y + 6*p2*x, cross),
                  (cross, radial + y*y*derivative + 6*p1*y + 2*p2*x))),
    )


def distortion_is_injective(coefficients, radius):
    # On the radius-R disk, bound negative contributions to J - I.
    # Each nonnegative radial coefficient adds a PSD term. Bound the
    # symmetric tangential derivative by its max absolute row sum.
    k1, k2, k3 = (max(0, -c) for c in coefficients[:3])
    p1, p2 = map(abs, coefficients[3:])
    r2 = radius * radius
    deviation = r2 * (3*k1 + r2 * (5*k2 + r2 * 7*k3)) + 8 * radius * (p1 + p2)
    # Reserve slack for floating-point evaluation of the norm bound.
    return isfinite(deviation) and deviation < 0.75


def invert_distortion(distorted, coefficients, radius):
    estimate = distorted.copy()
    if np.linalg.norm(estimate) > radius:
        estimate *= radius / float(np.linalg.norm(estimate))
    for _ in range(32):
        mapped, derivative = distortion_map(*estimate, coefficients)
        if not finite(mapped) or not finite(derivative):
            return None
        residual = distorted - mapped
        error = float(np.linalg.norm(residual))
        if error <= 2e-13 * max(1.0, float(np.linalg.norm(distorted))):
            return estimate
        try:
            step = np.linalg.solve(derivative, residual)
        except np.linalg.LinAlgError:
            return None
        attenuation = 1.0
        for _ in range(16):
            proposal = estimate + attenuation * step
            if np.linalg.norm(proposal) <= radius:
                candidate, _ = distortion_map(*proposal, coefficients)
                if np.linalg.norm(distorted - candidate) < error:
                    estimate = proposal
                    break
            attenuation /= 2
        else:
            return None
    return None


@dataclass(frozen=True)
class ProjectionModel:
    center: np.ndarray
    scale: np.ndarray
    origin: np.ndarray | None = None
    camera_to_projection: np.ndarray | None = None
    distortion: tuple | None = None

    def normalized(self, point):
        with np.errstate(over="ignore", invalid="ignore"):
            local = self.camera_to_projection @ (point - self.origin)
        if local[2] <= 0 or not finite(local):
            return None
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            coordinates = local[:2] / local[2]
        if not finite(coordinates):
            return None
        return coordinates, local[2]

    def forward(self, point, basis):
        # A small positive depth can have representable pixel coordinates
        # while its derivative exceeds binary64. The caller treats the
        # derivative and the projected point as separate observations.
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            if self.origin is None:
                return self.center + self.scale * point[:2], self.scale[:, None] * basis[:2]
            normalized = self.normalized(point)
            if normalized is None:
                return None
            coords, depth = normalized
            rotated_basis = self.camera_to_projection @ basis
            jac = (rotated_basis[:2] - np.outer(coords, rotated_basis[2])) / depth
            if self.distortion is not None:
                coords, derivative = distortion_map(*coords, self.distortion)
                jac = derivative @ jac
            return self.center + self.scale * coords, self.scale[:, None] * jac

    def sensor_ray(self, full_px, radius):
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            coords = (np.asarray(full_px) - self.center) / self.scale
        if not finite(coords):
            return None
        if self.origin is None:
            return np.array((*coords, 0)), np.array((0, 0, 1))
        if self.distortion is not None:
            if radius is None:
                return None
            coords = invert_distortion(coords, self.distortion, radius)
            if coords is None:
                return None
        with np.errstate(over="ignore", invalid="ignore"):
            direction = self.camera_to_projection.T @ np.array((*coords, 1))
        if not finite(direction):
            return None
        return self.origin, direction
