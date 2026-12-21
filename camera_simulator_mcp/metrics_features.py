"""Feature-domain evaluation. Diagnostic samples and proof evidence remain distinct."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from math import hypot, isfinite

from .geometry_contract import (
    BoundedExtremum, DomainQuery, Geometry, Interval, Known, ParameterValue,
    SampledExtremum, Segment, Unavailable, Witness,
)
from .metrics_decisions import (
    FOCUS_GATE, UNBOUNDED, UNREQUESTED, dependency_records, extremum_wire, failed, indeterminate,
    interval_decision, joint, pointer_value, unresolved, violates, witness_domain,
    witness_wire,
)

FRAME = "active_frame_margin_px"
CIRCLE = "image_circle_margin_mm"
RANGE = "working_range_margin_mm"
SCALE = "minimum_directional_scale_px_per_mm"
BLUR = "maximum_defocus_diameter_px"
SMEAR = "maximum_motion_smear_px"
MARGINS = (FRAME, CIRCLE, RANGE)
DOMAIN_FIELDS = {
    FRAME: "active_frame_minimum_margin_px",
    CIRCLE: "image_circle_minimum_margin_mm",
    RANGE: "working_range_minimum_margin_mm",
    SCALE: SCALE,
    BLUR: BLUR,
    SMEAR: SMEAR,
}
DECISION_FIELDS = {
    SCALE: "minimum_directional_scale_decision",
    BLUR: "maximum_defocus_decision",
    SMEAR: "maximum_motion_smear_decision",
}
BOUNDS_LIMIT = Unavailable("limit_reached", "The call's domain evaluation budget was exhausted.")


@dataclass
class Budget:
    samples: int = 512
    operations: int = 4096

    def evaluate(self, geometry: Geometry, query: DomainQuery):
        domain = geometry.evaluate_domain(query)
        # Every emitted record, including an invalid mapping, uses one sample.
        samples = len(domain.invalid_mapping_witnesses) + sum(
            len(getattr(getattr(domain, name), "samples", ())) for name in DOMAIN_FIELDS.values()
        )
        if not (samples <= domain.samples_used <= query.sample_budget
                and 0 <= domain.bound_operations_used <= query.bound_operation_budget):
            raise ValueError("Geometry returned inconsistent domain budget usage.")
        self.samples -= domain.samples_used
        self.operations -= domain.bound_operations_used
        return domain


def _as_samples(value, fallback, parameters):
    if isinstance(value, (BoundedExtremum, SampledExtremum)):
        return SampledExtremum(
            tuple(replace(sample, parameters=parameters) for sample in value.samples),
            fallback, value.validation, value.provenance_paths, value.assumption_paths,
        )
    return value


def _merge_nominal_samples(box_value, nominal, parameters):
    if isinstance(box_value, BoundedExtremum) or getattr(box_value, "samples", ()):
        return box_value
    if not getattr(nominal, "samples", ()):
        return box_value
    fallback = box_value.reason if isinstance(box_value, SampledExtremum) else box_value
    return _as_samples(nominal, fallback, parameters)


def _add_point_samples(geometry, segment, exposure, parameters, extrema, limit):
    """Use spare diagnostic records when geometry could project points without certifying a domain."""
    active = [
        metric for metric, value in extrema.items()
        if not getattr(value, "samples", ()) and not isinstance(value, BoundedExtremum)
        and (value.reason if isinstance(value, SampledExtremum) else value).code in {
            "bound_unavailable", "limit_reached", "invalid_mapping",
        }
    ]
    if not active or limit == 0:
        return 0
    a, b = segment.start_target_mm, segment.end_target_mm
    positions = (a, tuple(x / 2 + y / 2 for x, y in zip(a, b)), b)
    dt = (0.0,) if exposure.maximum == 0 else (0.0, exposure.maximum / 2, exposure.maximum)
    length = hypot(b[0] - a[0], b[1] - a[1])
    direction = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
    sampled = {metric: [] for metric in active}
    paths = {metric: [set(), set()] for metric in active}
    used = 0

    def append(metric, point, time, observed, other_time=None):
        nonlocal used
        if metric not in sampled or used >= limit or not isinstance(observed, Known):
            return
        if not isfinite(observed.value):
            return
        sampled[metric].append(Witness(point, time, observed.value, parameters, other_time))
        paths[metric][0].update(observed.provenance_paths)
        paths[metric][1].update(observed.assumption_paths)
        used += 1

    for point in positions:
        projections = []
        for time in dt:
            if used >= limit:
                break
            observed = geometry.evaluate_point(point, time)
            append(FRAME, point, time, observed.active_frame_margin_px)
            append(CIRCLE, point, time, observed.image_circle_margin_mm)
            append(RANGE, point, time, observed.working_range_margin_mm)
            append(BLUR, point, time, observed.defocus_diameter_px)
            projection = observed.projection
            if not isinstance(projection, Known):
                continue
            projections.append((time, projection))
            jacobian = projection.value.jacobian_px_per_mm
            if SCALE in sampled and isinstance(jacobian, Known):
                scale = hypot(*(sum(x * y for x, y in zip(row, direction)) for row in jacobian.value))
                append(SCALE, point, time, replace(jacobian, value=scale))
        for i, (time_a, projection_a) in enumerate(projections):
            for time_b, projection_b in projections[i if exposure.maximum == 0 else i + 1:]:
                delta = tuple(
                    x - y for x, y in zip(projection_a.value.full_px, projection_b.value.full_px)
                )
                append(SMEAR, point, time_a, replace(projection_a, value=hypot(*delta)), time_b)
        if used >= limit:
            break

    for metric, values in sampled.items():
        if values:
            original = extrema[metric]
            fallback = original.reason if isinstance(original, SampledExtremum) else original
            provenance, assumptions = paths[metric]
            extrema[metric] = SampledExtremum(
                tuple(values), fallback, "unvalidated" if metric == BLUR else "diagnostic",
                tuple(sorted(provenance)), tuple(sorted(assumptions)),
            )
    return used


def _decide_metric(metric, value, threshold, variable_threshold, valid_witness, has_box):
    if threshold is None:
        return unresolved(UNREQUESTED), []
    if metric == BLUR and not isinstance(value, Unavailable) and value.validation != "bench_verified":
        return unresolved(FOCUS_GATE), []
    lower_limit = metric in (*MARGINS, SCALE)
    counterexamples = []
    for sample in getattr(value, "samples", ()):
        if (sample.enclosure is None or (metric == SMEAR and sample.other_time_s is None)
                or not valid_witness(sample.target_mm, sample.time_s, sample.parameters,
                                     sample.other_time_s)):
            continue
        bounds = sample.enclosure
        if not (isfinite(bounds.minimum) and isfinite(bounds.maximum)
                and bounds.minimum <= sample.value <= bounds.maximum):
            continue
        sample_limit = (next(item.value for item in sample.parameters if item.path == variable_threshold)
                        if variable_threshold else threshold)
        if violates(bounds.maximum if lower_limit else bounds.minimum, sample_limit, lower_limit):
            counterexamples.append({"kind": "metric", "metric": metric, "witness": witness_wire(sample)})

    if isinstance(value, BoundedExtremum) and not variable_threshold:
        decision = interval_decision(value.extremum_interval, threshold, lower_limit)
        if decision["state"] != "indeterminate" and not (
            decision["state"] == "pass" and counterexamples
        ):
            return decision, counterexamples
    if counterexamples:
        if has_box:
            return indeterminate("counterexample", "An allowed configuration violates this requirement."), counterexamples
        return failed(), counterexamples
    if isinstance(value, Unavailable):
        return unresolved(value, decision=True), []
    if isinstance(value, SampledExtremum):
        return indeterminate(value.reason.code, value.reason.detail), []
    return unresolved(UNBOUNDED, decision=True), []


def evaluate_features(request: Mapping, geometry: Geometry, box, budget: Budget):
    exposure = Interval(0.0, geometry.summary.exposure_duration_s)
    nominal_parameters = tuple(ParameterValue(item.path, pointer_value(request, item.path)) for item in box)
    varying = {item.path for item in box if item.bounds.minimum != item.bounds.maximum}
    features = request["features"]
    output = []

    for index, feature in enumerate(features):
        segment = Segment(tuple(feature["start_target_mm"]), tuple(feature["end_target_mm"]))
        feature_path = f"/features/{index}"
        request_varies = any(
            path == "/exposure/duration_s" or path.startswith("/target/size_mm/")
            or path.startswith(f"{feature_path}/start_target_mm/")
            or path.startswith(f"{feature_path}/end_target_mm/")
            for path in varying
        )
        sample_limit = budget.samples // (len(features) - index)
        operations = budget.operations // (len(features) - index)
        domain = budget.evaluate(geometry, DomainQuery(
            segment, exposure, () if request_varies else box, sample_limit, operations,
        ))
        extrema = {metric: getattr(domain, name) for metric, name in DOMAIN_FIELDS.items()}
        invalid = domain.invalid_mapping_witnesses
        spare_samples = sample_limit - domain.samples_used
        if request_varies:
            extrema = {metric: _as_samples(value, UNBOUNDED, nominal_parameters) for metric, value in extrema.items()}
            invalid = tuple(replace(value, parameters=nominal_parameters) for value in invalid)
        elif box and spare_samples and any(
            (isinstance(value, Unavailable) and value.code in {"bound_unavailable", "invalid_mapping"})
            or (isinstance(value, SampledExtremum) and not value.samples) for value in extrema.values()
        ):
            nominal = budget.evaluate(geometry, DomainQuery(
                segment, exposure, (), spare_samples, operations - domain.bound_operations_used,
            ))
            spare_samples -= nominal.samples_used
            extrema = {metric: _merge_nominal_samples(value, getattr(nominal, DOMAIN_FIELDS[metric]), nominal_parameters)
                       for metric, value in extrema.items()}
            invalid += tuple(replace(value, parameters=nominal_parameters) for value in nominal.invalid_mapping_witnesses)

        budget.samples -= _add_point_samples(
            geometry, segment, exposure, nominal_parameters, extrema, spare_samples,
        )
        requirements = feature["requirements"]
        for metric, value in extrema.items():
            if isinstance(value, Unavailable):
                continue
            provenance, assumptions = dependency_records(request["provenance"], [
                *(value.provenance_paths or ("/camera", "/optics", "/target")),
                *value.assumption_paths, "/exposure",
                *(["/image_circle"] if metric == CIRCLE else []),
                f"{feature_path}/start_target_mm", f"{feature_path}/end_target_mm",
                *([f"{feature_path}/requirements/{metric}"] if metric in requirements else []),
            ])
            extrema[metric] = replace(
                value, provenance_paths=provenance, assumption_paths=assumptions,
            )

        def valid_witness(point, time, parameters, other_time=None):
            return witness_domain(
                point, time, parameters, request, index, segment, exposure.maximum, box, other_time,
            )

        visibility_limits = [FRAME]
        if requirements.get("image_circle"):
            visibility_limits.append(CIRCLE)
        if requirements.get("working_range"):
            visibility_limits.append(RANGE)
        decisions = {}
        counterexamples = []
        for metric, value in extrema.items():
            threshold = (0.0 if metric in visibility_limits else None) if metric in MARGINS else requirements.get(metric)
            path = f"{feature_path}/requirements/{metric}"
            decisions[metric], witnesses = _decide_metric(
                metric, value, threshold, path if path in varying else None, valid_witness, bool(box),
            )
            counterexamples.extend(witnesses)

        visibility = joint([decisions[metric] for metric in visibility_limits])
        invalid_counterexamples = [
            {"kind": "invalid_mapping", "target_mm": list(witness.target_mm), "time_s": witness.time_s,
             "parameters": [{"path": item.path, "value": item.value} for item in witness.parameters],
             "reason": witness.reason}
            for witness in invalid if valid_witness(witness.target_mm, witness.time_s, witness.parameters)
        ]
        if invalid_counterexamples and visibility["state"] != "fail":
            visibility = (
                indeterminate("invalid_mapping", "An allowed configuration has an invalid projection on the segment.")
                if box else failed("invalid_mapping", "A witness certifies an invalid projection on the segment.")
            )
        required = [decisions[metric] for metric in DECISION_FIELDS if metric in requirements]
        if requirements.get("visibility") or len(visibility_limits) > 1:
            required.append(visibility)
        output.append({
            "id": feature["id"],
            "requirements": dict(requirements),
            "coverage": {**{metric: extremum_wire(extrema[metric]) for metric in MARGINS}, "decision": visibility},
            **{metric: extremum_wire(extrema[metric]) for metric in DECISION_FIELDS},
            **{key: decisions[metric] for metric, key in DECISION_FIELDS.items()},
            "joint_decision": joint(required),
            "counterexamples": (invalid_counterexamples + counterexamples)[:256],
        })

    return output
