"""Analytical fixtures for the production geometry entry point."""

from copy import deepcopy
from dataclasses import asdict
from fractions import Fraction
import json
from math import asin, pi, sqrt
import unittest

from camera_simulator_mcp.geometry import GeometryInputError, prepare_geometry
from camera_simulator_mcp.geometry_contract import (
    BoundedExtremum, DomainQuery, Interval, Known, ParameterInterval, SampledExtremum, Segment,
    Unavailable,
)
from tests.test_geometry_contract import FIXTURE_PATH, assert_shared_geometry_contract


def fixture():
    return json.loads(FIXTURE_PATH.read_text())["request"]


def physical():
    request = fixture()
    config = request["candidate_configuration"]
    request["camera"] = {"full_size_px": [200, 200], "pixel_pitch_mm": .01}
    request["target"]["size_mm"] = [100, 100]
    request["target"]["position_z"] = {"value_mm": 156.25, "reference": "sensor"}
    request["exposure"] = {"duration_s": 1, "velocity_target_mm_per_s": [0, 0]}
    request["optics"] = {
        "mode": "conventional_physical",
        "anchor": {
            "kind": "measured", "effective_focal_length_mm": 25,
            "rear_principal_distance_mm": 31.25,
            "focus_distance": {"value_mm": 125, "reference": "front_principal_plane"},
            "applicability": {"configuration": deepcopy(config), "evidence": "Analytical fixture."},
        },
        "lens_pose": {
            "shift_xy_mm": [0, 0], "tilt_xy_rad": [0, 0], "pivot": "effective_principal_point",
        },
        "spacing": {"kind": "unchanged"},
        "f_number": 5,
    }
    return request


def calibrated(distortion):
    request = fixture()
    config = request["candidate_configuration"]
    request["camera"] = {
        "full_size_px": [200, 200], "pixel_pitch_mm": .01,
        "active_crop": {"origin_px": [50, 137], "size_px": [100, 10]},
    }
    request["target"]["size_mm"] = [1, 1]
    request["target"]["position_z"] = {"value_mm": 1, "reference": "sensor"}
    request["target"]["position_xy_camera_mm"] = [0, .5]
    request["exposure"] = {"duration_s": 1, "velocity_target_mm_per_s": [0, 0]}
    request["optics"] = {
        "mode": "calibrated",
        "intrinsics": {"fx_px": 50, "fy_px": 50, "cx_px": 100, "cy_px": 100},
        "projection_center_camera_mm": [0, 0, 0],
        "camera_to_calibration_euler_xyz_rad": [0, 0, 0],
        "distortion": distortion,
        "applicability": {"configuration": deepcopy(config), "evidence": "Analytical fixture."},
    }
    return request


class OpticalGeometryTest(unittest.TestCase):
    def test_production_adapter_parity(self):
        assert_shared_geometry_contract(self, prepare_geometry)

    def test_centered_projection_inverse_sampling_and_defocus(self):
        request = physical()
        geometry = prepare_geometry(request)
        point = geometry.evaluate_point((4, 0), 0)
        self.assertEqual(point.projection.value.full_px, (199.5, 99.5))
        self.assertEqual(point.projection.value.jacobian_px_per_mm.value, ((25, 0), (0, 25)))
        self.assertEqual(point.active_frame_margin_px.value, 0)
        self.assertEqual(geometry.sensor_to_target((199.5, 99.5), 0).value, (4, 0))
        self.assertEqual(geometry.summary.best_focus_plane.value.offset_mm, -156.25)
        self.assertEqual(geometry.summary.best_focus_intersection_at_start.value.kind, "coincident")
        self.assertAlmostEqual(point.defocus_diameter_px.value, 0)
        request["target"]["position_z"]["value_mm"] = 131.25
        displaced = prepare_geometry(request)
        blur = displaced.evaluate_point((0, 0), 0).defocus_diameter_px
        self.assertAlmostEqual(blur.value, 31.25)
        self.assertEqual(blur.validation, "unvalidated")
        proof = displaced.evaluate_domain(DomainQuery(Segment((0, 0), (1, 0)), Interval(0, 1),
                                                     bound_operation_budget=8))
        self.assertIsInstance(proof.maximum_defocus_diameter_px, BoundedExtremum)
        self.assertLessEqual(proof.maximum_defocus_diameter_px.extremum_interval.minimum, 31.25)
        self.assertGreaterEqual(proof.maximum_defocus_diameter_px.extremum_interval.maximum, 31.25)

    def test_target_tilt_lens_shift_and_combined_focus(self):
        request = physical()
        request["target"]["rotation_xyz_rad"] = [0, pi/6, 0]
        angled = prepare_geometry(request)
        self.assertEqual(angled.summary.best_focus_intersection_at_start.value.kind, "segment")
        self.assertAlmostEqual(angled.evaluate_point((0, 0), 0).defocus_diameter_px.value, 0)
        self.assertGreater(angled.evaluate_point((5, 0), 0).defocus_diameter_px.value, 0)
        request["target"]["rotation_xyz_rad"] = [0, 0, 0]
        request["optics"]["lens_pose"]["shift_xy_mm"] = [2, 0]
        shifted = prepare_geometry(request)
        self.assertEqual(shifted.evaluate_point((0, 0), 0).projection.value.full_px, (-150.5, 99.5))
        self.assertEqual(shifted.summary.best_focus_intersection_at_start.value.kind, "coincident")

        request["optics"]["lens_pose"]["tilt_xy_rad"] = [0, asin(7/25)]
        combined = prepare_geometry(request)
        focus_z = 156.25
        focus_x = (955 - 5*focus_z) / 8.75
        focus = combined.summary.best_focus_intersection_at_start.value
        self.assertEqual(focus.kind, "segment")
        self.assertAlmostEqual(focus.points_target_mm[0][0], focus_x)
        self.assertAlmostEqual(focus.points_target_mm[1][0], focus_x)
        self.assertAlmostEqual(combined.evaluate_point((focus_x, 0), 0).defocus_diameter_px.value, 0)
        self.assertGreater(combined.evaluate_point((0, 0), 0).defocus_diameter_px.value, 0)
        self.assertEqual(combined.evaluate_point((0, 0), 0).projection.value.full_px, (-150.5, 99.5))

    def test_registration_sign_and_measured_ring(self):
        for mounts, ring, expected in (
            (("C", "C"), 0, 0), (("CS", "CS"), 0, 0),
            (("CS", "C"), 0, -5), (("CS", "C"), 5, 0), (("C", "CS"), 0, 5),
        ):
            with self.subTest(mounts=mounts, ring=ring):
                request = fixture()
                request["mount"] = dict(zip(("camera_mount", "lens_mount"), mounts, strict=True),
                                        installed_spacing_mm=ring)
                mount = prepare_geometry(request).summary.mount
                self.assertEqual(mount.registration_error_mm.value, expected)
                self.assertTrue(mount.nominal_thread_match.value)
        request = physical()
        ring = {"camera_mount": "CS", "lens_mount": "C", "installed_spacing_mm": 5}
        request["reference"]["mount"] = deepcopy(ring)
        request["mount"] = deepcopy(ring)
        request["optics"]["spacing"] = {"kind": "mount_registration", "baseline": {"kind": "measured_reference"}}
        old = prepare_geometry(request)
        self.assertEqual(old.summary.mount.applied_axial_change_mm.value, 0)
        self.assertEqual(old.summary.mount.reference_registration_error_mm.value, 0)
        self.assertEqual(old.summary.best_focus_plane.value.offset_mm, -156.25)
        request["reference"]["fixed_quantities"].remove("axial_spacing")
        request["candidate_configuration"]["spacing_setting_id"] = "ring removed"
        request["mount"]["installed_spacing_mm"] = 0
        new = prepare_geometry(request)
        self.assertEqual(new.summary.mount.applied_axial_change_mm.value, -5)
        self.assertAlmostEqual(new.summary.best_focus_plane.value.offset_mm, -551.25)
        request["optics"]["spacing"] = {"kind": "explicit_net_change", "added_mm": 0}
        with self.assertRaises(GeometryInputError) as error:
            prepare_geometry(request)
        self.assertEqual(error.exception.path, "/optics/spacing/added_mm")

    def test_partial_reference_and_front_distance_proxy(self):
        request = physical()
        anchor = request["optics"]["anchor"]
        del anchor["rear_principal_distance_mm"]
        anchor["focus_distance"] = {"value_mm": 156.25, "reference": "sensor"}
        request["mount"] = {"camera_mount": "C", "lens_mount": "C", "installed_spacing_mm": 0}
        geometry = prepare_geometry(request)
        self.assertEqual(geometry.summary.mount.registration_error_mm.value, 0)
        self.assertEqual(geometry.evaluate_point((0, 0), 0).projection.code, "missing_reference_baseline")

        anchor["focus_distance"] = {"value_mm": 125, "reference": "front_lens_proxy"}
        request["target"]["position_z"] = {"value_mm": 125, "reference": "front_lens_proxy"}
        geometry = prepare_geometry(request)
        self.assertEqual(geometry.summary.front_lens_proxy_paths,
                         ("/optics/anchor/focus_distance", "/target/position_z"))
        self.assertAlmostEqual(geometry.evaluate_point((0, 0), 0).defocus_diameter_px.value, 0)

    def test_image_circle_is_independent_of_mount_and_travel(self):
        request = physical()
        request["optics"]["lens_pose"]["shift_xy_mm"] = [2, 0]
        request["constraints"] = [
            {"id": "travel", "required": True, "quantity": "lens_shift_x_mm",
             "allowed": {"minimum": -1, "maximum": 1}},
            {"id": "spacer", "required": True, "quantity": "installed_spacing_mm",
             "allowed": {"minimum": 0, "maximum": 1}},
        ]
        request["image_circle"] = {"diameter_mm": 3}
        unknown = prepare_geometry(request)
        self.assertIsInstance(unknown.summary.image_circle_active_sensor_minimum_margin_mm, Unavailable)
        self.assertIsInstance(unknown.evaluate_point((0, 0), 0).projection, Known)
        self.assertEqual([c.status for c in unknown.summary.constraints], ["exceeded", "unknown"])

        request["image_circle"].update({
            "center_camera_mm": [0, 0, 0], "normal_camera": [0, 0, 1],
            "sensor_mapping": {"kind": "coplanar"},
            "applicability": {"configuration": request["candidate_configuration"], "evidence": "Fixture."},
        })
        known = prepare_geometry(request)
        self.assertAlmostEqual(known.summary.image_circle_active_sensor_minimum_margin_mm.value, 1.5 - sqrt(2))
        self.assertIsInstance(known.summary.mount.nominal_thread_match, Unavailable)

    def test_calibration_warp_uses_full_pixels_and_certifies_clipped_interior_witness(self):
        request = calibrated({"k1": 1, "k2": 0, "k3": 0, "p1": .05, "p2": .01})
        geometry = prepare_geometry(request)
        left = geometry.evaluate_point((-.5, 0), 0)
        right = geometry.evaluate_point((.5, 0), 0)
        center = geometry.evaluate_point((0, 0), 0)
        self.assertAlmostEqual(left.projection.value.full_px[1], 139.75)
        self.assertAlmostEqual(right.projection.value.full_px[1], 140.25)
        self.assertAlmostEqual(center.projection.value.active_px[1], -3.875)
        self.assertGreaterEqual(left.active_frame_margin_px.value, 0)
        self.assertGreaterEqual(right.active_frame_margin_px.value, 0)
        recovered = geometry.sensor_to_target(center.projection.value.full_px, 0)
        self.assertIsInstance(recovered, Known)
        self.assertAlmostEqual(recovered.value[0], 0)
        self.assertAlmostEqual(recovered.value[1], 0)
        self.assertIsInstance(geometry.summary.target_frame_margins_at_start_px, Unavailable)
        result = geometry.evaluate_domain(DomainQuery(Segment((-.5, 0), (.5, 0)), Interval(0, 0),
                                                       sample_budget=8, bound_operation_budget=8))
        evidence = result.active_frame_minimum_margin_px
        self.assertIsInstance(evidence, SampledExtremum)
        self.assertTrue(any(w.enclosure is not None and w.enclosure.maximum < 0 for w in evidence.samples))

    def test_stale_calibration_and_disabled_prescription_preserve_nominal_mount(self):
        request = calibrated({"k1": 0, "k2": 0, "k3": 0, "p1": 0, "p2": 0})
        request["candidate_configuration"]["spacing_setting_id"] = "spacer added"
        request["mount"] = {"camera_mount": "C", "lens_mount": "C", "installed_spacing_mm": 1}
        stale = prepare_geometry(request)
        self.assertEqual(stale.summary.distortion_applied.code, "configuration_mismatch")
        self.assertEqual(stale.evaluate_point((0, 0), 0).projection.code, "configuration_mismatch")
        self.assertEqual(stale.summary.mount.registration_error_mm.value, 1)
        request["optics"] = {"mode": "centered_prescription"}
        disabled = prepare_geometry(request)
        self.assertEqual(disabled.evaluate_point((0, 0), 0).projection.code, "capability_disabled")
        self.assertEqual(disabled.summary.mount.registration_error_mm.value, 1)

    def test_reference_plane_only_uses_applicable_stated_fov(self):
        request = fixture()
        request["optics"] = {
            "mode": "reference_plane",
            "framing": {
                "at_distance": deepcopy(request["target"]["position_z"]),
                "scale": {"kind": "field_of_view", "axis": "horizontal", "extent_mm": 5},
                "full_sensor_center_px": [4.5, 3.5],
                "applicability": {"configuration": request["candidate_configuration"], "evidence": "Fixture."},
            },
        }
        reference = prepare_geometry(request)
        self.assertEqual(reference.summary.field_of_view_at_start_target_plane_mm.value, (2.5, 3))
        self.assertEqual(reference.evaluate_point((1, 0), 0).projection.value.full_px, (6.5, 3.5))
        request["target"]["position_z"]["value_mm"] += 1
        stale_plane = prepare_geometry(request)
        self.assertEqual(stale_plane.evaluate_point((0, 0), 0).projection.code, "unsupported_combination")

    def test_telecentric_uncertainty_preserves_each_configuration_extremum(self):
        geometry = prepare_geometry(fixture())
        query = DomainQuery(
            Segment((0, 0), (.25, 0)), Interval(0, 0),
            (ParameterInterval("/target/position_z/value_mm", Interval(10, 13)),),
            bound_operation_budget=8,
        )
        evaluation = geometry.evaluate_domain(query)
        self.assertEqual(evaluation.working_range_minimum_margin_mm.extremum_interval, Interval(-1, 2))
        self.assertTrue(evaluation.active_frame_minimum_margin_px.extremum_interval.minimum > 0)

    def test_angled_projective_bounds_cover_independent_sample_extrema(self):
        request = physical()
        request["target"]["rotation_xyz_rad"] = [.13, -.29, .09]
        request["optics"]["lens_pose"]["tilt_xy_rad"] = [.1, -.2]
        request["exposure"]["velocity_target_mm_per_s"] = [.5, .25]
        geometry = prepare_geometry(request)
        segment = Segment((-2, 0), (2, 0))
        result = geometry.evaluate_domain(DomainQuery(segment, Interval(0, 1), sample_budget=12,
                                                       bound_operation_budget=8))
        values = [geometry.evaluate_point((-2 + i/5, 0), time/20)
                  for i in range(21) for time in range(21)]
        margin = min(p.active_frame_margin_px.value for p in values)
        scale = min(sqrt(sum(row[0]**2 for row in p.projection.value.jacobian_px_per_mm.value))
                    for p in values)
        smears = []
        for i in range(21):
            point = (-2 + i/5, 0)
            first = geometry.evaluate_point(point, 0).projection.value.full_px
            last = geometry.evaluate_point(point, 1).projection.value.full_px
            smears.append(sqrt(sum((a-b)**2 for a, b in zip(first, last, strict=True))))
        for observed, expected in (
            (result.active_frame_minimum_margin_px, margin),
            (result.minimum_directional_scale_px_per_mm, scale),
            (result.maximum_motion_smear_px, max(smears)),
        ):
            self.assertIsInstance(observed, BoundedExtremum)
            self.assertLessEqual(observed.extremum_interval.minimum, expected + 1e-10)
            self.assertGreaterEqual(observed.extremum_interval.maximum, expected - 1e-10)
        self.assertLessEqual(result.samples_used, 12)
        self.assertLessEqual(result.bound_operations_used, 8)

    def test_certified_invalid_projection_is_not_an_unsupported_mapping(self):
        request = physical()
        request["target"]["rotation_xyz_rad"] = [0, .1, 0]
        request["target"]["position_z"]["value_mm"] = 40
        geometry = prepare_geometry(request)
        evaluation = geometry.evaluate_domain(
            DomainQuery(Segment((0, 0), (1, 0)), Interval(0, 0), sample_budget=1,
                        bound_operation_budget=1)
        )
        self.assertEqual(evaluation.invalid_mapping_witnesses[0].target_mm, (0, 0))
        self.assertEqual(evaluation.samples_used, 1)
        self.assertEqual(evaluation.bound_operations_used, 1)

    def test_registration_can_disprove_calibration_labels(self):
        request = calibrated({"k1": 0, "k2": 0, "k3": 0, "p1": 0, "p2": 0})
        reference_mount = {"camera_mount": "CS", "lens_mount": "C", "installed_spacing_mm": 5}
        request["reference"]["mount"] = reference_mount
        request["mount"] = {**reference_mount, "installed_spacing_mm": 0}
        geometry = prepare_geometry(request)
        self.assertEqual(geometry.summary.mount.registration_error_mm.value, -5)
        self.assertEqual(geometry.summary.mount.reference_registration_error_mm.value, 0)
        self.assertEqual(geometry.evaluate_point((0, 0), 0).projection.code, "configuration_mismatch")
        self.assertEqual(geometry.summary.distortion_applied.code, "configuration_mismatch")

    def test_warped_samples_cannot_move_an_inclusive_endpoint_outside(self):
        request = calibrated({"k1": 1, "k2": 0, "k3": 0, "p1": 0, "p2": 0})
        request["target"]["position_xy_camera_mm"] = [0, 0]
        request["optics"]["intrinsics"].update(fx_px=128, cx_px=115.5, cy_px=140)
        geometry = prepare_geometry(request)
        segment = Segment((-.29, 0), (.25, 0))
        result = geometry.evaluate_domain(DomainQuery(segment, Interval(0, 0),
                                                       sample_budget=8, bound_operation_budget=8))
        witnesses = result.active_frame_minimum_margin_px.samples
        self.assertEqual(geometry.evaluate_point(segment.end_target_mm, 0).active_frame_margin_px.value, 0)
        self.assertTrue(any(w.target_mm == segment.end_target_mm and w.enclosure == Interval(0, 0)
                            for w in witnesses))
        self.assertFalse(any(w.enclosure is not None and w.enclosure.maximum < 0 for w in witnesses))

    def test_warped_witness_coordinates_are_exactly_on_oblique_segment(self):
        request = calibrated({"k1": 1, "k2": 0, "k3": 0, "p1": 0, "p2": 0})
        geometry = prepare_geometry(request)
        segment = Segment((-.29, -.13), (.25, .075))
        result = geometry.evaluate_domain(DomainQuery(segment, Interval(.1, .3),
                                                       sample_budget=40, bound_operation_budget=8))
        witnesses = result.active_frame_minimum_margin_px.samples
        self.assertTrue(witnesses)
        sx, sy = map(Fraction, segment.start_target_mm)
        ex, ey = map(Fraction, segment.end_target_mm)
        for witness in witnesses:
            x, y = map(Fraction, witness.target_mm)
            self.assertGreaterEqual(x, sx)
            self.assertLessEqual(x, ex)
            self.assertEqual((x-sx)*(ey-sy), (y-sy)*(ex-sx))
            self.assertGreaterEqual(witness.time_s, .1)
            self.assertLessEqual(witness.time_s, .3)

    def test_warped_moving_feature_retains_certified_temporal_midpoint_clip(self):
        request = calibrated({"k1": 1, "k2": 0, "k3": 0, "p1": .05, "p2": .01})
        request["exposure"]["velocity_target_mm_per_s"] = [1, 0]
        geometry = prepare_geometry(request)
        segment = Segment((-.5, 0), (-.5, .01))
        for point in (segment.start_target_mm, segment.end_target_mm):
            for time in (0, 1):
                self.assertGreater(geometry.evaluate_point(point, time).active_frame_margin_px.value, 0)
        result = geometry.evaluate_domain(DomainQuery(segment, Interval(0, 1),
                                                       sample_budget=8, bound_operation_budget=8))
        witnesses = result.active_frame_minimum_margin_px.samples
        self.assertTrue(any(w.time_s == .5 and w.enclosure is not None and w.enclosure.maximum < 0
                            for w in witnesses))

    def test_projected_point_survives_nonrepresentable_jacobian(self):
        request = calibrated({"k1": 0, "k2": 0, "k3": 0, "p1": 0, "p2": 0})
        request["target"]["position_z"]["value_mm"] = 1e-305
        request["target"]["rotation_xyz_rad"] = [0, .4, 0]
        projection = prepare_geometry(request).evaluate_point((0, 0), 0).projection
        self.assertIsInstance(projection, Known)
        self.assertEqual(projection.value.full_px[0], 100)
        self.assertAlmostEqual(projection.value.full_px[1] / 2.5e306, 1)
        self.assertIsInstance(projection.value.jacobian_px_per_mm, Unavailable)

    def test_field_of_view_uses_camera_axes_even_when_chart_rolls(self):
        request = fixture()
        request["camera"] = {"full_size_px": [8, 8], "pixel_pitch_mm": .01}
        request["optics"]["magnification"] = .01
        request["optics"]["full_sensor_center_px"] = [3.5, 3.5]
        request["target"]["rotation_xyz_rad"] = [0, 0, pi/4]
        fov = prepare_geometry(request).summary.field_of_view_at_start_target_plane_mm.value
        self.assertAlmostEqual(fov[0], 8)
        self.assertAlmostEqual(fov[1], 8)

    def test_mount_diagnostics_encode_as_finite_json_numbers(self):
        request = physical()
        reference_mount = {"camera_mount": "CS", "lens_mount": "C", "installed_spacing_mm": 5}
        request["reference"]["mount"] = reference_mount
        request["mount"] = deepcopy(reference_mount)
        request["optics"]["lens_pose"]["shift_xy_mm"] = [1, 0]
        summary = prepare_geometry(request).summary
        encoded = json.loads(json.dumps(asdict(summary), allow_nan=False))
        self.assertEqual(encoded["mount"]["applied_axial_change_mm"]["value"], 0)
        self.assertIs(type(summary.mount.applied_axial_change_mm.value), float)
        request["reference"]["fixed_quantities"].remove("axial_spacing")
        request["candidate_configuration"]["spacing_setting_id"] = "ring removed"
        request["mount"]["installed_spacing_mm"] = 0
        request["optics"]["spacing"] = {"kind": "mount_registration", "baseline": {"kind": "measured_reference"}}
        summary = prepare_geometry(request).summary
        encoded = json.loads(json.dumps(asdict(summary), allow_nan=False))
        self.assertEqual(encoded["mount"]["applied_axial_change_mm"]["value"], -5)
        self.assertIs(type(summary.mount.applied_axial_change_mm.value), float)

    def test_extreme_finite_pixel_pitch_preserves_forward_projection(self):
        request = fixture()
        request["camera"]["pixel_pitch_mm"] = 1e308
        geometry = prepare_geometry(request)
        self.assertEqual(geometry.evaluate_point((0, 0), 0).projection.value.full_px, (4.5, 3.5))
        self.assertEqual(geometry.sensor_to_target((4.5, 3.5), 0).value, (0, 0))
        self.assertEqual(geometry.sensor_to_target((1, 1), 0).code, "invalid_mapping")
        self.assertEqual(geometry.summary.field_of_view_at_start_target_plane_mm.code, "invalid_mapping")
