"""Decision and area acceptance against the frozen development geometry."""

import json
from math import hypot
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import unittest

from jsonschema import Draft202012Validator

from camera_simulator_mcp.geometry_contract import (
    BoundedExtremum, ConstraintEvaluation, DomainEvaluation, Interval, InvalidMappingWitness,
    Known, ParameterValue, SampledExtremum, Unavailable, Witness,
)
from camera_simulator_mcp.metrics import evaluate_metrics
from tests.geometry_stub import FixtureGeometry

FIXTURE = Path(__file__).parent / "fixtures" / "telecentric_affine.json"
RESPONSE = FIXTURE.parents[2] / "schemas" / "v1" / "response.schema.json"
NO_BOUND = Unavailable("bound_unavailable", "No continuous proof for the fixture.")


class ScriptedGeometry(FixtureGeometry):
    """Inject a hand-checkable domain result through the frozen interface."""

    def __init__(self, request, evaluate, mode="calibrated"):
        super().__init__(request)
        self._summary = replace(self.summary, mode=mode)
        self.evaluate = evaluate

    def evaluate_domain(self, query):
        return self.evaluate(query)


def scripted(**metrics):
    outputs = dict.fromkeys((
        "active_frame_minimum_margin_px", "image_circle_minimum_margin_mm",
        "working_range_minimum_margin_mm", "minimum_directional_scale_px_per_mm",
        "maximum_defocus_diameter_px", "maximum_motion_smear_px",
    ), NO_BOUND)
    outputs.update(metrics)
    used = sum(len(getattr(value, "samples", ())) for value in outputs.values())
    return DomainEvaluation(**outputs, samples_used=used)


def exact(value, validation="diagnostic"):
    return BoundedExtremum(Interval(value, value), validation)


class MetricsTest(unittest.TestCase):
    def setUp(self):
        self.request = json.loads(FIXTURE.read_text())["request"]

    def feature(self, geometry):
        return evaluate_metrics(self.request, geometry)["features"][0]

    def bound(self, path, minimum, maximum):
        self.request["provenance"].append({
            "path": path, "kind": "assumed", "source": "Analytical fixture.",
            "applicable_configuration": self.request["candidate_configuration"],
            "bounds": {"minimum": minimum, "maximum": maximum},
        })

    def test_motion_exposure_and_exact_inclusive_thresholds(self):
        geom = FixtureGeometry(self.request)
        feature = self.feature(geom)
        self.assertEqual(feature["coverage"]["decision"]["state"], "fail")
        self.assertEqual(feature["maximum_motion_smear_decision"]["state"], "pass")
        self.assertEqual(feature["minimum_directional_scale_decision"]["state"], "pass")
        self.assertEqual(feature["counterexamples"][0]["witness"]["time_s"], 1)
        for duration, velocity, smear in [(0, 1, 0), (1, 0, 0), (.25, 1, .5), (1, .25, .5)]:
            self.request["exposure"].update(duration_s=duration, velocity_target_mm_per_s=[velocity, 0])
            feature = self.feature(FixtureGeometry(self.request))
            self.assertEqual(feature["coverage"]["decision"]["state"], "pass")
            self.assertEqual(
                feature["maximum_motion_smear_px"]["extremum_interval"],
                {"minimum": smear, "maximum": smear},
            )

    def test_visibility_separate_from_empty_joint_and_circle_unknown(self):
        requirements = self.request["features"][0]["requirements"]
        requirements.clear()
        feature = self.feature(FixtureGeometry(self.request))
        self.assertEqual(feature["coverage"]["decision"]["state"], "fail")
        self.assertEqual(feature["joint_decision"]["state"], "unavailable")
        requirements["image_circle"] = True
        self.request["exposure"]["duration_s"] = 0
        feature = self.feature(FixtureGeometry(self.request))
        self.assertEqual(feature["coverage"]["decision"]["state"], "indeterminate")
        self.assertEqual(feature["coverage"]["image_circle_margin_mm"]["state"], "unavailable")

    def test_unsupported_box_retains_passing_nominal_samples(self):
        self.request["exposure"]["duration_s"] = 0
        self.bound("/target/rotation_xyz_rad/2", -.25, .25)
        feature = self.feature(FixtureGeometry(self.request))
        frame = feature["coverage"]["active_frame_margin_px"]
        self.assertEqual(frame["state"], "sampled")
        self.assertTrue(all(sample["value"] >= 0 for sample in frame["samples"]))
        self.assertEqual(frame["samples"][0]["parameters"], [
            {"path": "/target/rotation_xyz_rad/2", "value": 0},
        ])
        self.assertEqual(feature["coverage"]["decision"]["state"], "indeterminate")
        self.assertEqual(feature["joint_decision"]["state"], "indeterminate")
        self.assertEqual(feature["counterexamples"], [])

    def test_uncertain_duration_cannot_use_nominal_smear_bound(self):
        self.request["exposure"]["duration_s"] = 0
        self.bound("/exposure/duration_s", 0, 2)
        feature = self.feature(FixtureGeometry(self.request))
        self.assertEqual(feature["maximum_motion_smear_px"]["state"], "sampled")
        self.assertEqual(feature["maximum_motion_smear_decision"]["state"], "indeterminate")

    def test_variable_threshold_cannot_use_nominal_threshold_for_proof(self):
        self.request["features"][0]["requirements"] = {"minimum_directional_scale_px_per_mm": 2}
        self.bound("/features/0/requirements/minimum_directional_scale_px_per_mm", 1, 3)
        feature = self.feature(ScriptedGeometry(self.request, lambda _: scripted(
            minimum_directional_scale_px_per_mm=exact(2),
        )))
        self.assertEqual(feature["minimum_directional_scale_decision"]["state"], "indeterminate")

    def test_spatial_and_temporal_interior_and_blur_scale_witnesses(self):
        self.request["features"][0]["requirements"] = {
            "visibility": True, "minimum_directional_scale_px_per_mm": 2,
            "maximum_defocus_diameter_px": 1, "maximum_motion_smear_px": 2,
        }
        # Margins are 1 - 8*s*(1-s) or 1 - 8*t*(1-t). Every endpoint
        # sample passes, but the certified interior witness has margin -1.
        for spatial in (True, False):
            with self.subTest(spatial=spatial):
                a, b = ((0, 0), (.5, 0)) if spatial else ((0, 0), (0, 0))
                last_time = 0 if spatial else 1
                middle = (.25, 0) if spatial else (0, 0)
                middle_time = 0 if spatial else .5
                samples = (
                    Witness(a, 0, 1), Witness(b, last_time, 1),
                    Witness(middle, middle_time, -1, enclosure=Interval(-1, -1)),
                )
                blur = SampledExtremum((
                    Witness((0, 0), 0, 0), Witness((.5, 0), 1, 0),
                    Witness((.25, 0), .5, 2, enclosure=Interval(2, 2)),
                ), NO_BOUND, "bench_verified")
                scale = SampledExtremum((
                    Witness((0, 0), 0, 2), Witness((.5, 0), 1, 2),
                    Witness((.25, 0), .5, 1, enclosure=Interval(1, 1)),
                ), NO_BOUND, "diagnostic")
                feature = self.feature(ScriptedGeometry(self.request, lambda _: scripted(
                    active_frame_minimum_margin_px=SampledExtremum(samples, NO_BOUND, "diagnostic"),
                    minimum_directional_scale_px_per_mm=scale, maximum_defocus_diameter_px=blur,
                    maximum_motion_smear_px=exact(2),
                )))
                self.assertEqual(feature["coverage"]["decision"]["state"], "fail")
                self.assertEqual(feature["maximum_defocus_decision"]["state"], "fail")
                self.assertEqual(feature["minimum_directional_scale_decision"]["state"], "fail")
                self.assertEqual(feature["maximum_motion_smear_decision"]["state"], "pass")
                self.assertEqual(len(feature["counterexamples"]), 3)

    def test_unvalidated_blur_withholds_even_out_of_tolerance_decision(self):
        self.request["features"][0]["requirements"] = {
            "maximum_defocus_diameter_px": 1, "maximum_motion_smear_px": 2,
        }
        feature = self.feature(ScriptedGeometry(self.request, lambda _: scripted(
            maximum_defocus_diameter_px=exact(10, "unvalidated"),
            maximum_motion_smear_px=exact(2),
        )))
        self.assertEqual(feature["maximum_defocus_diameter_px"]["state"], "bounded")
        self.assertEqual(feature["maximum_defocus_decision"]["state"], "unavailable")
        self.assertEqual(feature["maximum_motion_smear_decision"]["state"], "pass")
        self.assertEqual(feature["joint_decision"]["state"], "indeterminate")

    def test_unsound_witnesses_and_observations_are_never_used_for_failure(self):
        def domain(query):
            a = query.segment.start_target_mm
            return scripted(active_frame_minimum_margin_px=SampledExtremum((
                Witness(a, 0, -1),  # Missing enclosure.
                Witness((0, .25), 0, -1, enclosure=Interval(-1, -1)),  # Off segment.
                Witness(a, 2, -1, enclosure=Interval(-1, -1)),  # Outside exposure.
            ), NO_BOUND, "diagnostic"))
        feature = self.feature(ScriptedGeometry(self.request, domain))
        self.assertEqual(feature["coverage"]["decision"]["state"], "indeterminate")
        self.assertEqual(feature["counterexamples"], [])

    def test_mixed_uncertainty_witness_and_universal_failure_are_distinct(self):
        path = "/exposure/velocity_target_mm_per_s/0"
        self.bound(path, 0, 2)
        self.request["features"][0]["requirements"] = {"maximum_motion_smear_px": 2}
        params = (ParameterValue(path, 2),)

        def geometry(range_):
            return ScriptedGeometry(self.request, lambda _: scripted(maximum_motion_smear_px=BoundedExtremum(
                range_, "diagnostic", (
                    Witness((.25, 0), 0, 4, params, other_time_s=1, enclosure=Interval(4, 4)),
                ),
            )))

        mixed = self.feature(geometry(Interval(0, 4)))
        self.assertEqual(mixed["joint_decision"]["state"], "indeterminate")
        self.assertEqual(mixed["counterexamples"][0]["witness"]["other_time_s"], 1)
        self.assertEqual(mixed["counterexamples"][0]["witness"]["parameters"][0]["value"], 2)
        failed = self.feature(geometry(Interval(3, 4)))
        self.assertEqual(failed["joint_decision"]["state"], "fail")

    def test_invalid_mapping_requires_complete_admissible_witness(self):
        path = "/target/rotation_xyz_rad/2"
        self.bound(path, -.25, .25)
        self.request["features"][0]["requirements"] = {"visibility": True}

        def domain(query):
            params = (ParameterValue(path, .25),) if query.uncertainty else ()
            return replace(scripted(), invalid_mapping_witnesses=(
                InvalidMappingWitness((.25, 0), 0, params, "Singular projection."),
            ), samples_used=1)

        feature = self.feature(ScriptedGeometry(self.request, domain))
        self.assertEqual(feature["coverage"]["decision"]["state"], "indeterminate")
        self.assertEqual(feature["counterexamples"][0]["kind"], "invalid_mapping")

    def test_focus_denominators_and_grid_alignment_at_t0(self):
        request = self.request
        request["coverage"].update(maximum_defocus_diameter_px=1, minimum_visible_and_in_focus_fraction=.2)
        request["features"] = []

        class FocusGeometry(FixtureGeometry):
            def __init__(self, request, cropped):
                super().__init__(request)
                self.cropped = cropped
                self._summary = replace(self.summary, mode="conventional_physical")

            def evaluate_point(self, point, time):
                value = super().evaluate_point(point, time)
                v = point[1]
                return replace(
                    value, active_frame_margin_px=Known(-v if self.cropped else 1, "diagnostic"),
                    defocus_diameter_px=Known(0 if v <= 0 else 2, "bench_verified"),
                )

        full = evaluate_metrics(request, FocusGeometry(request, False))
        clipped = evaluate_metrics(request, FocusGeometry(request, True))
        a, b = (result["focus_grid"] for result in (full, clipped))
        self.assertEqual(a["visible_fraction_whole_target"]["value"], 1)
        self.assertEqual(b["visible_fraction_whole_target"]["value"], .5)
        self.assertEqual(a["visible_and_in_focus_fraction_whole_target"]["value"], .5)
        self.assertEqual(b["visible_and_in_focus_fraction_whole_target"]["value"], .5)
        self.assertEqual(a["in_focus_fraction_of_visible"]["value"], .5)
        self.assertEqual(b["in_focus_fraction_of_visible"]["value"], 1)
        self.assertEqual(a["samples"][0]["target_mm"], [-1.5, -1.5])
        self.assertEqual(a["samples"][0]["pixel_full"]["value"], [1.5, .5])
        self.assertEqual(a["samples"][0]["pixel_active"]["value"], [-.5, -.5])
        self.assertEqual(a["samples"][-1]["target_mm"], [1.5, 1.5])
        self.assertEqual(clipped["whole_target_focus_decision"]["state"], "indeterminate")

    def test_area_corners_outside_can_enclose_visible_target(self):
        self.request["features"] = []
        self.request["coverage"]["minimum_visible_fraction"] = .8
        result = evaluate_metrics(self.request, FixtureGeometry(self.request))
        self.assertEqual(result["focus_grid"]["visible_fraction_whole_target"]["value"], .75)
        bounds = result["whole_target_visible_fraction_bounds"]["value"]
        self.assertLessEqual(bounds["minimum"], .46875)  # True: 2.5 x 3 mm within 4 x 4 mm.
        self.assertGreater(bounds["minimum"], 0)
        self.assertEqual(bounds["maximum"], 1)
        self.assertEqual(result["whole_target_visibility_decision"]["state"], "indeterminate")
        self.request["coverage"]["minimum_visible_fraction"] = .1
        result = evaluate_metrics(self.request, FixtureGeometry(self.request))
        self.assertEqual(result["whole_target_visibility_decision"]["state"], "pass")

    def test_visible_area_proof_includes_input_provenance(self):
        self.request["features"] = []
        self.request["coverage"]["minimum_visible_fraction"] = .4
        result = evaluate_metrics(self.request, FixtureGeometry(self.request))
        self.assertEqual(result["whole_target_visibility_decision"]["state"], "pass")
        bound = result["whole_target_visible_fraction_bounds"]
        self.assertEqual(bound["value"], {"minimum": .46875, "maximum": 1.0})
        expected = ["/camera", "/coverage", "/optics", "/target"]
        self.assertEqual(bound["provenance_paths"], expected)
        self.assertEqual(bound["assumption_paths"], expected)

    def test_unavailable_grid_coverage_limits_are_omitted(self):
        self.request["coverage"].update(require_image_circle=True, maximum_defocus_diameter_px=1)
        result = evaluate_metrics(self.request, FixtureGeometry(self.request))
        grid = result["focus_grid"]
        self.assertEqual(grid["coverage_limits_evaluated"], ["active_frame", "working_range"])
        self.assertEqual(grid["visible_fraction_whole_target"]["state"], "unavailable")
        self.assertEqual(grid["visible_and_in_focus_fraction_whole_target"]["state"], "unavailable")

    def test_uncertainty_withholds_proofs_at_nominal_grid_centers(self):
        self.request["exposure"]["duration_s"] = 0
        nominal = evaluate_metrics(self.request, FixtureGeometry(self.request))["focus_grid"]
        self.assertEqual(nominal["samples"][10]["visibility"]["state"], "pass")
        self.assertEqual(nominal["samples"][11]["visibility"]["state"], "fail")
        for limits, index in (((0, 1), 10), ((-1, 0), 11)):
            with self.subTest(limits=limits):
                self.bound("/target/position_xy_camera_mm/0", *limits)
                grid = evaluate_metrics(self.request, FixtureGeometry(self.request))["focus_grid"]
                point = grid["samples"][index]
                self.assertEqual(point["visibility"]["state"], "indeterminate")
                self.assertNotIn("basis", point["visibility"])
                self.assertEqual(point["pixel_active"], nominal["samples"][index]["pixel_active"])
                estimate = grid["visible_fraction_whole_target"]
                self.assertEqual(estimate["value"], nominal["visible_fraction_whole_target"]["value"])
                self.assertEqual(estimate["validation"], "diagnostic")
                self.assertIn("/target/position_xy_camera_mm/0", estimate["assumption_paths"])
                self.request["provenance"].pop()

    def test_uncertainty_withholds_whole_sensor_circle_proof(self):
        self.request["exposure"]["duration_s"] = 0
        self.request["image_circle"] = {
            "diameter_mm": .1, "center_camera_mm": [0, 0, 0], "normal_camera": [0, 0, 1],
            "sensor_mapping": {"kind": "coplanar"},
        }
        geometry = FixtureGeometry(self.request)
        margin = .05 - hypot(.03, .03)
        geometry._summary = replace(
            geometry.summary, image_circle_active_sensor_minimum_margin_mm=Known(margin, "diagnostic"),
        )
        circle = evaluate_metrics(self.request, geometry)["whole_active_sensor_image_circle"]
        self.assertEqual(circle["decision"]["state"], "pass")
        self.bound("/image_circle/diameter_mm", .05, .1)
        circle = evaluate_metrics(self.request, geometry)["whole_active_sensor_image_circle"]
        self.assertEqual(circle["minimum_margin_mm"]["value"], margin)
        self.assertEqual(circle["decision"]["state"], "indeterminate")

    def add_travel_constraint(self):
        self.request["constraints"] = [{
            "id": "travel", "quantity": "lens_shift_x_mm",
            "allowed": {"minimum": -2, "maximum": 2}, "required": True,
        }]
        self.request["provenance"].append({**self.request["provenance"][0], "path": "/constraints"})

    def test_missing_or_mismatched_required_constraint_prevents_pass(self):
        self.add_travel_constraint()
        self.request["exposure"]["duration_s"] = 0
        value = Known(1, "diagnostic")
        for evaluations in [(), (ConstraintEvaluation("other-id", True, "met", value),),
                            (ConstraintEvaluation("travel", False, "met", value),)]:
            with self.subTest(evaluations=evaluations):
                geometry = FixtureGeometry(self.request)
                geometry._summary = replace(geometry.summary, constraints=evaluations)
                result = evaluate_metrics(self.request, geometry)
                self.assertEqual(result["features"][0]["joint_decision"]["state"], "pass")
                self.assertEqual(result["assembly_decision"]["state"], "indeterminate")
                self.assertEqual(result["assembly_decision"]["reason"]["code"], "required_constraint_unknown")
                returned = result["constraints"][0]
                self.assertEqual((returned["id"], returned["required"], returned["status"]),
                                 ("travel", True, "unknown"))

    def test_nominal_constraints_are_diagnostics_under_uncertainty(self):
        self.request["features"] = []
        self.add_travel_constraint()
        geometry = FixtureGeometry(self.request)
        constraint = ConstraintEvaluation("travel", True, "exceeded", Known(3, "diagnostic"))
        geometry._summary = replace(geometry.summary, constraints=(constraint,))
        self.assertEqual(evaluate_metrics(self.request, geometry)["assembly_decision"]["state"], "fail")
        self.bound("/target/rotation_xyz_rad/2", -.25, .25)
        result = evaluate_metrics(self.request, geometry)
        self.assertEqual(result["constraints"][0]["status"], "exceeded")
        self.assertEqual(result["assembly_decision"]["state"], "indeterminate")
        self.request["provenance"].pop()
        geometry._summary = replace(geometry.summary, constraints=(replace(constraint, status="unknown"),))
        self.assertEqual(evaluate_metrics(self.request, geometry)["assembly_decision"]["state"], "indeterminate")

    def test_diagnostic_and_bound_budgets_are_cumulative(self):
        self.request["features"] = [
            {**self.request["features"][0], "id": str(index), "requirements": {"visibility": True}}
            for index in range(64)
        ]
        self.request["coverage"]["minimum_visible_fraction"] = .1
        used = [0, 0]

        def domain(query):
            used[0] += query.sample_budget
            used[1] += query.bound_operation_budget
            start = query.segment.start_target_mm
            samples = (Witness(start, 0, 1),) * query.sample_budget
            return replace(scripted(active_frame_minimum_margin_px=SampledExtremum(
                samples, NO_BOUND, "diagnostic",
            )), bound_operations_used=query.bound_operation_budget)

        result = evaluate_metrics(self.request, ScriptedGeometry(self.request, domain, "telecentric"))
        self.assertEqual(used, [512, 4096])
        self.assertTrue(all(feature["joint_decision"]["state"] == "indeterminate" for feature in result["features"]))
        self.assertEqual(result["whole_target_visibility_decision"]["reason"]["code"], "limit_reached")

    def test_repeatability_render_invariance_and_wire_schema(self):
        once = evaluate_metrics(self.request, FixtureGeometry(self.request))
        images = deepcopy(self.request)
        images["render"] = {"mode": "images", "max_motion_samples": 6, "focus_overlay": True}
        self.assertEqual(once, evaluate_metrics(images, FixtureGeometry(images)))
        self.assertEqual(once, evaluate_metrics(self.request, FixtureGeometry(self.request)))
        config = self.request["candidate_configuration"]
        missing = once["mount"]["nominal_thread_match"]
        result = {
            "model": "telecentric", "configuration": config, "reference": self.request["reference"],
            "frames": {
                "camera": "physical_sensor_center_x_right_y_down_z_scene",
                "image": "upright_full_sensor_integer_pixel_centers",
                "crop": "full_sensor_top_left_pixel_center_offset",
                "target": "chart_center_u_right_v_down", "time": "seconds_since_exposure_start",
            },
            "units": {"length": "mm", "time": "s", "angle": "rad", "image": "px", "directional_scale": "px/mm"},
            "provenance": self.request["provenance"], "decision_scope": {"kind": "single_configuration"},
            **once, "render": dict.fromkeys(("active_frame_png", "native_crop_png", "focus_overlay_png"), missing),
        }
        schema = json.loads(RESPONSE.read_text())
        response = {"schema_version": "1.0", "status": "ok", "result": result}
        errors = list(Draft202012Validator(schema).iter_errors(response))
        if errors:
            self.fail([(list(error.absolute_path), error.validator)
                       for error in errors[0].context])
        json.dumps(result, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
