"""Budgeted continuous certificates and diagnostic geometry samples."""

from __future__ import annotations

from dataclasses import dataclass, replace
from fractions import Fraction
from math import hypot, inf, isfinite, ldexp, nextafter, sqrt

from .geometry_contract import (
    BoundedExtremum, DomainEvaluation, Interval, InvalidMappingWitness, Known, SampledExtremum, Unavailable, Witness,
)
from .geometry_projective import Range
from .geometry_projection import rational


NO_BOUND = Unavailable("bound_unavailable", "A conservative enclosure is unavailable for this geometry.")
NO_BUDGET = Unavailable("limit_reached", "The domain evaluation budget is exhausted.")
NO_CIRCLE = Unavailable("missing_input", "Image-circle reference geometry is incomplete.")
NO_RANGE = Unavailable("not_applicable", "This mode has no declared telecentric working range.")


@dataclass(frozen=True)
class ExactAffine:
    """Unrotated chart at fixed depth, with rational pixel map coefficients."""

    offset: tuple[Fraction, Fraction]
    scale: tuple[Fraction, Fraction]
    defocus: Fraction | None = None


def _enclosure(value):
    approx = float(value)
    lower = nextafter(approx, -inf) if approx > value else approx
    upper = nextafter(approx, inf) if approx < value else approx
    return Interval(lower, upper)


def _sqrt_enclosure(square):
    if square == 0:
        return Interval(0.0, 0.0)
    exponent = (square.numerator.bit_length() - square.denominator.bit_length()) // 2
    scaled = square / Fraction(2) ** (2 * exponent)
    approx = ldexp(sqrt(float(scaled)), exponent)
    lower, upper = approx, approx
    while Fraction(lower)**2 > square:
        lower = nextafter(lower, -inf)
    while Fraction(upper)**2 < square:
        upper = nextafter(upper, inf)
    return Interval(lower, upper)


def _sample_positions(start, end):
    yield start
    yield end
    exact_start, exact_end = tuple(map(rational, start)), tuple(map(rational, end))
    delta = tuple(b-a for a, b in zip(exact_start, exact_end, strict=True))
    axis = 0 if delta[0] else 1
    for numerator, denominator in ((1, 2), (1, 4), (3, 4), (1, 8), (3, 8), (5, 8), (7, 8)):
        fraction = Fraction(numerator, denominator)
        point = tuple(float(a + fraction*d) for a, d in zip(exact_start, delta, strict=True))
        exact_point = tuple(map(rational, point))
        # Rounding two coordinates independently can move a point off an
        # oblique segment. The coordinates carried by a witness must
        # themselves be admissible, regardless of the intended sample.
        parameter = (exact_point[axis] - exact_start[axis]) / delta[axis]
        if 0 <= parameter <= 1 and all(
            value == origin + parameter*step
            for value, origin, step in zip(exact_point, exact_start, delta, strict=True)
        ):
            yield point


def _samples(geometry, query):
    start, end = query.segment.start_target_mm, query.segment.end_target_mm
    first, last = query.exposure_s.minimum, query.exposure_s.maximum
    midpoint = float((rational(first) + rational(last)) / 2)
    times = tuple(dict.fromkeys(time for time in (first, last, midpoint) if first <= time <= last))
    samples = {}
    for point in _sample_positions(start, end):
        for time in times:
            if (point, time) in samples:
                continue
            if len(samples) >= query.sample_budget:
                return samples
            samples[point, time] = geometry.evaluate_point(point, time)
    return samples


def _sampled(geometry, query, evidence):
    if not evidence:
        return NO_BOUND, NO_BOUND, NO_BOUND, NO_BOUND, NO_BOUND, NO_BOUND
    found = [[] for _ in range(6)]
    times_by_point = {}
    start, end = query.segment.start_target_mm, query.segment.end_target_mm
    difference = tuple(b-a for a, b in zip(start, end, strict=True))
    length = hypot(*difference)
    direction = tuple(component / length for component in difference)
    for (point, time), evidence_point in evidence.items():
        values = (
            evidence_point.active_frame_margin_px, evidence_point.image_circle_margin_mm,
            evidence_point.working_range_margin_mm,
        )
        for index, value in enumerate(values):
            if isinstance(value, Known):
                exact_margin = (
                    geometry._exact_warped_margin(point, time)
                    if index == 0 and geometry.exact_warped is not None else None
                )
                enclosure = _enclosure(exact_margin) if exact_margin is not None else None
                nominal = float(exact_margin) if exact_margin is not None else value.value
                found[index].append(Witness(point, time, nominal, enclosure=enclosure))
        projection = evidence_point.projection
        if isinstance(projection, Known):
            times_by_point.setdefault(point, []).append((time, projection.value.full_px))
            jac = projection.value.jacobian_px_per_mm
            if isinstance(jac, Known):
                directional = hypot(*(sum(a*b for a, b in zip(row, direction, strict=True)) for row in jac.value))
                if isfinite(directional):
                    found[3].append(Witness(point, time, directional))
        if isinstance(evidence_point.defocus_diameter_px, Known):
            found[4].append(Witness(point, time, evidence_point.defocus_diameter_px.value))
    for point, positions in times_by_point.items():
        pairs = [(t1, t2, hypot(p1[0]-p2[0], p1[1]-p2[1]))
                 for t1, p1 in positions for t2, p2 in positions if t1 <= t2]
        first, last, distance = max(pairs, key=lambda item: item[2])
        if isfinite(distance):
            found[5].append(Witness(point, first, distance, other_time_s=last))
    circle_reason = geometry.circle if isinstance(geometry.circle, Unavailable) else NO_BOUND
    if geometry.lens is not None and geometry.lens.f_number is not None:
        focus_reason = NO_BOUND
    else:
        focus_reason = next(iter(evidence.values())).defocus_diameter_px
        if isinstance(focus_reason, Known):
            focus_reason = NO_BOUND
    provenance = geometry.observe(None, "/camera", "/target", "/exposure", "/optics", "/mount", "/reference/mount", "/image_circle")
    metrics = (NO_BOUND, circle_reason, NO_RANGE if geometry.window is None else NO_BOUND,
               NO_BOUND, focus_reason, NO_BOUND)
    for index, witnesses in enumerate(found):
        witnesses.sort(key=lambda w: w.value, reverse=index >= 4)
    # Count wire evidence records individually. Keep each metric's strongest
    # observation first, then spend any remaining room on further observations.
    selected = [[] for _ in found]
    remaining = query.sample_budget
    for rank in range(max(map(len, found), default=0)):
        for index, witnesses in enumerate(found):
            if remaining and rank < len(witnesses):
                selected[index].append(witnesses[rank])
                remaining -= 1
    return tuple(
        SampledExtremum(tuple(samples), NO_BOUND, "unvalidated" if index == 4 else "diagnostic",
                       provenance.provenance_paths, provenance.assumption_paths)
        if samples else reason
        for index, (samples, reason) in enumerate(zip(selected, metrics, strict=True))
    )


def _uncertainty_supported(geometry, query):
    if not query.uncertainty:
        return True
    if geometry.summary.mode != "telecentric" or len(query.uncertainty) != 1:
        return False
    return query.uncertainty[0].path == "/target/position_z/value_mm"


def _exact_metrics(geometry, query, sampled):
    model = geometry.exact_affine
    endpoints = (query.segment.start_target_mm, query.segment.end_target_mm)
    times = (query.exposure_s.minimum, query.exposure_s.maximum)
    speed = tuple(map(rational, geometry.velocity))
    crop_u, crop_v = geometry.sensor.active_crop.origin_full_px
    width, height = geometry.sensor.active_crop.size_px

    def full_pixel(point, time):
        return tuple(offset + scale * (Fraction(value) + velocity * Fraction(time))
                     for offset, scale, value, velocity in zip(model.offset, model.scale, point, speed, strict=True))

    def frame_margin(point, time):
        full_u, full_v = full_pixel(point, time)
        u, v = full_u - crop_u, full_v - crop_v
        half = Fraction(1, 2)
        return min(u + half, width - half - u, v + half, height - half - v)

    corners = [(point, time) for point in endpoints for time in times]
    point, time = min(corners, key=lambda corner: frame_margin(*corner))
    minimum_frame = frame_margin(point, time)
    frame_enclosure = _enclosure(minimum_frame)

    displacement = Fraction(times[1]) - Fraction(times[0])
    smear_square = displacement**2 * sum((s*v)**2 for s, v in zip(model.scale, speed, strict=True))
    smear = _sqrt_enclosure(smear_square)
    delta = tuple(Fraction(b)-Fraction(a) for a, b in zip(*endpoints, strict=True))
    scale_square = sum((s*d)**2 for s, d in zip(model.scale, delta, strict=True)) / sum(d**2 for d in delta)
    scale = _sqrt_enclosure(scale_square)
    budget = query.bound_operation_budget
    operations_used = 0
    # These are shared exact corner evaluations for four optional metrics. A
    # budget unit is charged per named domain certificate exposed to callers.
    observations = list(sampled)
    proof_witnesses = 0

    def set_bound(index, interval, *paths, validation="diagnostic", witness=None):
        nonlocal operations_used, proof_witnesses
        if operations_used >= budget:
            if isinstance(observations[index], Unavailable) and observations[index] == NO_BOUND:
                observations[index] = NO_BUDGET
            return
        record = geometry.observe(None, *paths)
        witnesses = ()
        if witness is not None and not query.uncertainty and proof_witnesses < query.sample_budget:
            witnesses = (witness,)
            proof_witnesses += 1
        observations[index] = BoundedExtremum(
            interval, validation, witnesses, record.provenance_paths, record.assumption_paths
        )
        operations_used += 1

    layout = ("/camera", "/target", "/exposure", "/optics", "/mount", "/reference/mount")
    set_bound(0, frame_enclosure, *layout, witness=Witness(point, time, float(minimum_frame), enclosure=frame_enclosure))
    set_bound(5, smear, *layout, witness=Witness(endpoints[0], times[0], (smear.minimum / 2 + smear.maximum / 2),
                                               other_time_s=times[1], enclosure=smear))
    set_bound(3, scale, *layout)

    if geometry.window is not None:
        low, high = map(Fraction, geometry.window)
        if query.uncertainty:
            bounds = query.uncertainty[0].bounds
            nearest, farthest = map(Fraction, (bounds.minimum, bounds.maximum))
        else:
            nearest = farthest = Fraction(geometry.center_z)

        def depth_margin(z):
            return min(z - low, high - z)

        best_z = max(nearest, min(farthest, (low + high) / 2))
        worst = min(depth_margin(nearest), depth_margin(farthest))
        best = depth_margin(best_z)
        set_bound(2, Interval(_enclosure(worst).minimum, _enclosure(best).maximum), "/optics", "/target")
    if model.defocus is not None:
        set_bound(4, _enclosure(model.defocus), *layout, validation="unvalidated")
    if not isinstance(geometry.circle, Unavailable):
        radius, center, origin, matrix = geometry.circle
        c0x, c0y = map(rational, geometry.camera_center_px)
        pitch = Fraction(geometry.sensor.pixel_pitch_mm)
        # Affine images of the domain lie in the convex hull of the corners,
        # so the largest disk-plane distance is attained at some corner.
        distances = []
        for point, time in corners:
            fpx, fpy = full_pixel(point, time)
            sx, sy = (c0x - fpx) * pitch, (c0y - fpy) * pitch
            distances.append(sum(
                (rational(o) - rational(c) + rational(row[0])*sx + rational(row[1])*sy)**2
                for c, o, row in zip(center, origin, matrix, strict=True)
            ))
        distance = _sqrt_enclosure(max(distances))
        r = Fraction(radius)
        lower = _enclosure(r - Fraction(distance.maximum)).minimum
        upper = _enclosure(r - Fraction(distance.minimum)).maximum
        set_bound(1, Interval(lower, upper), *layout, "/image_circle")
    return DomainEvaluation(*observations, samples_used=proof_witnesses, bound_operations_used=operations_used)


def _range_enclosure(value):
    return Interval(_enclosure(value.lo).minimum, _enclosure(value.hi).maximum)


def _domain_min(values):
    return Range(min(value.lo for value in values), min(value.hi for value in values))


def _projective_metrics(geometry, query):
    model = geometry.bounded_projective
    endpoints = (query.segment.start_target_mm, query.segment.end_target_mm)
    times = (query.exposure_s.minimum, query.exposure_s.maximum)
    speed = geometry.velocity
    prepared, invalid = model.prepare_domain(endpoints, times, speed)
    if prepared is None and invalid is None:
        return None
    circle_reason = geometry.circle if isinstance(geometry.circle, Unavailable) else NO_BOUND
    range_reason = NO_RANGE if geometry.window is None else NO_BOUND
    focus_reason = geometry.no_defocus if geometry.lens is None else NO_BOUND
    base = (NO_BOUND, circle_reason, range_reason, NO_BOUND, focus_reason, NO_BOUND)
    if invalid is not None:
        witnesses = ()
        if query.sample_budget:
            reason = "The projective depth or real object conjugate is outside its valid domain."
            witnesses = (InvalidMappingWitness(invalid[0], invalid[1], (), reason),)
        return DomainEvaluation(*base, invalid_mapping_witnesses=witnesses,
                                samples_used=len(witnesses), bound_operations_used=1)

    results = list(base)
    operations_used, samples_used = 0, 0
    layout = geometry.observe(None, "/camera", "/target", "/exposure", "/optics", "/mount", "/reference/mount")

    def publish(index, interval, witnesses=()):
        nonlocal operations_used, samples_used
        if operations_used == query.bound_operation_budget:
            results[index] = NO_BUDGET
            return
        results[index] = BoundedExtremum(
            interval, "diagnostic", witnesses, layout.provenance_paths, layout.assumption_paths
        )
        operations_used += 1
        samples_used += len(witnesses)

    width, height = geometry.sensor.active_crop.size_px
    origin_x, origin_y = geometry.sensor.active_crop.origin_full_px
    left, right = map(Range.point, (origin_x - .5, origin_x + width - .5))
    top, bottom = map(Range.point, (origin_y - .5, origin_y + height - .5))
    margins = []
    for location, (homogeneous, _, _) in prepared:
        u, v = model.full_pixel(homogeneous)
        margins.append((_domain_min((u-left, right-u, v-top, bottom-v)), location))
    frame = _range_enclosure(_domain_min([margin for margin, _ in margins]))
    witnesses = ()
    if query.sample_budget:
        worst, (point, at_time) = min(margins, key=lambda entry: entry[0].hi)
        enclosure = _range_enclosure(worst)
        nominal = (enclosure.minimum / 2 + enclosure.maximum / 2)
        witnesses = (Witness(point, at_time, nominal, enclosure=enclosure),)
    publish(0, frame, witnesses)

    coordinates = tuple(homogeneous for _, (homogeneous, _, _) in prepared)
    if operations_used < query.bound_operation_budget:
        smear_square = model.smear_square(coordinates, times, speed)
        publish(5, Interval(_sqrt_enclosure(smear_square.lo).minimum,
                            _sqrt_enclosure(smear_square.hi).maximum))
    if operations_used < query.bound_operation_budget:
        delta = tuple(rational(b)-rational(a) for a, b in zip(*endpoints, strict=True))
        scale_square = model.directional_square(coordinates, delta)
        publish(3, Interval(_sqrt_enclosure(scale_square.lo).minimum,
                            _sqrt_enclosure(scale_square.hi).maximum))
    if geometry.window is not None and operations_used < query.bound_operation_budget:
        low, high = map(Range.point, geometry.window)
        range_margins = [_domain_min((z-low, high-z)) for _, (_, _, z) in prepared]
        publish(2, _range_enclosure(_domain_min(range_margins)))

    remaining = query.sample_budget - samples_used
    if remaining > 0 and any(result == NO_BOUND for result in results):
        reduced = replace(query, sample_budget=remaining)
        evidence = _samples(geometry, reduced)
        diagnostics = _sampled(geometry, reduced, evidence)
        for index, entry in enumerate(results):
            if entry == NO_BOUND and isinstance(diagnostics[index], SampledExtremum):
                results[index] = diagnostics[index]
                samples_used += len(results[index].samples)
    return DomainEvaluation(*results, samples_used=samples_used, bound_operations_used=operations_used)


def evaluate_domain(geometry, query):
    if geometry.model_failure is not None:
        failure = geometry.model_failure
        return DomainEvaluation(failure, geometry.circle if isinstance(geometry.circle, Unavailable) else failure,
                                failure if geometry.window is not None else NO_RANGE, failure, failure, failure)
    if query.uncertainty and (geometry.exact_affine is None or not _uncertainty_supported(geometry, query)):
        return DomainEvaluation(
            NO_BOUND, geometry.circle if isinstance(geometry.circle, Unavailable) else NO_BOUND,
            NO_BOUND if geometry.window is not None else NO_RANGE, NO_BOUND,
            geometry.no_defocus if geometry.lens is None else NO_BOUND, NO_BOUND,
        )
    exact = geometry.exact_affine is not None and query.bound_operation_budget > 0
    if exact:
        circle_reason = geometry.circle if isinstance(geometry.circle, Unavailable) else NO_BOUND
        range_reason = NO_RANGE if geometry.window is None else NO_BOUND
        focus_reason = (
            geometry.no_defocus if geometry.lens is None else
            geometry.evaluate_point(query.segment.start_target_mm, query.exposure_s.minimum).defocus_diameter_px
        )
        if isinstance(focus_reason, Known):
            focus_reason = NO_BOUND
        try:
            return _exact_metrics(geometry, query, (NO_BOUND, circle_reason, range_reason, NO_BOUND, focus_reason, NO_BOUND))
        except (OverflowError, ValueError):
            # A real certificate cannot be serialized outside finite binary64.
            pass
    if geometry.bounded_projective is not None and not query.uncertainty and query.bound_operation_budget:
        try:
            projective = _projective_metrics(geometry, query)
            if projective is not None:
                return projective
        except (OverflowError, ValueError, ZeroDivisionError):
            pass
    evidence = {} if query.uncertainty else _samples(geometry, query)
    results = list(_sampled(geometry, query, evidence))
    if not evidence:
        if isinstance(geometry.circle, Unavailable):
            results[1] = geometry.circle
        if geometry.window is None:
            results[2] = NO_RANGE
        if geometry.lens is None:
            results[4] = geometry.no_defocus
        if geometry.exact_affine is not None:
            results = [NO_BUDGET if result == NO_BOUND else result for result in results]
    records_used = sum(len(result.samples) for result in results if isinstance(result, SampledExtremum))
    return DomainEvaluation(*results, samples_used=records_used)
