"""Adversarial metric fixtures that exercise the production projection."""

from copy import deepcopy
from importlib.util import find_spec
import json
from pathlib import Path
import unittest

from camera_simulator_mcp.geometry_contract import Known
from camera_simulator_mcp.metrics import evaluate_metrics
from tests.geometry_stub import FixtureGeometry

FIXTURE = Path(__file__).parent / "fixtures" / "telecentric_affine.json"


def telecentric_request():
    return json.loads(FIXTURE.read_text())["request"]


def distorted_request():
    request = telecentric_request()
    candidate = dict(request["candidate_configuration"], optical_train_id="brown-conrady-development",
                     sensor_configuration_id="200x200-upright")
    request["candidate_configuration"] = candidate
    request["reference"]["configuration"] = candidate
    for record in request["provenance"]:
        record["applicable_configuration"] = candidate
    request["camera"] = {
        "full_size_px": [200, 200], "pixel_pitch_mm": .01,
        "active_crop": {"origin_px": [20, 137], "size_px": [160, 50]},
    }
    request["optics"] = {
        "mode": "calibrated", "intrinsics": {"fx_px": 50, "fy_px": 50, "cx_px": 100, "cy_px": 100},
        "projection_center_camera_mm": [0, 0, 0],
        "camera_to_calibration_euler_xyz_rad": [0, 0, 0],
        "distortion": {"k1": 1, "k2": 0, "k3": 0, "p1": .05, "p2": .01},
        "applicability": {"configuration": candidate, "evidence": "Analytical distortion fixture."},
    }
    request["target"].update(size_mm=[14, 2], position_xy_camera_mm=[0, 5])
    request["coverage"]["require_working_range"] = False
    request["exposure"] = {"duration_s": 0, "velocity_target_mm_per_s": [0, 0]}
    request["features"] = [{
        "id": "bar", "start_target_mm": [-5, 0], "end_target_mm": [5, 0],
        "requirements": {"visibility": True},
    }]
    return request


@unittest.skipUnless(
    find_spec("camera_simulator_mcp.geometry"),
    "Production geometry is absent in the standalone metrics checkout.",
)
class ProductionMetricsTest(unittest.TestCase):
    def setUp(self):
        from camera_simulator_mcp.geometry import prepare_geometry

        self.prepare = prepare_geometry

    def assert_clipped_interior(self, request, time_points, spatial):
        geometry = self.prepare(request)
        values = [geometry.evaluate_point(point, time) for point, time in time_points]
        actual = []
        for point in values:
            self.assertIsInstance(point.projection, Known)
            actual.append(point.projection.value.full_px[1])
        for expected, value in zip([139.75, 133.125, 140.25], actual):
            self.assertAlmostEqual(expected, value, places=10)
        self.assertGreaterEqual(values[0].active_frame_margin_px.value, 0)
        self.assertLess(values[1].active_frame_margin_px.value, 0)
        self.assertGreaterEqual(values[2].active_frame_margin_px.value, 0)
        result = evaluate_metrics(request, geometry)
        feature = result["features"][0]
        self.assertEqual(feature["coverage"]["decision"]["state"], "fail")
        witness = next(
            item["witness"] for item in feature["counterexamples"]
            if item["kind"] == "metric" and item["metric"] == "active_frame_margin_px"
        )
        self.assertLess(witness["enclosure"]["maximum"], 0)
        if spatial:
            self.assertGreater(witness["target_mm"][0], -5)
            self.assertLess(witness["target_mm"][0], 5)
        else:
            self.assertGreater(witness["time_s"], 0)
            self.assertLess(witness["time_s"], 1)
        repeated_request = deepcopy(request)
        self.assertEqual(result, evaluate_metrics(repeated_request, self.prepare(repeated_request)))

    def test_brown_conrady_feature_exits_crop_inside_segment(self):
        request = distorted_request()
        self.assert_clipped_interior(request, [((-5, 0), 0), ((0, 0), 0), ((5, 0), 0)], True)

    def test_brown_conrady_feature_exits_crop_between_exposure_endpoints(self):
        request = distorted_request()
        request["features"][0]["end_target_mm"] = [-5, .125]
        request["exposure"] = {"duration_s": 1, "velocity_target_mm_per_s": [10, 0]}
        self.assert_clipped_interior(request, [((-5, 0), 0), ((-5, 0), .5), ((-5, 0), 1)], False)

    def test_shared_affine_fixture_matches_numeric_metrics(self):
        request = telecentric_request()
        production = evaluate_metrics(request, self.prepare(request))
        stub = evaluate_metrics(request, FixtureGeometry(request))
        for result in (stub, production):
            feature = result["features"][0]
            self.assertEqual(feature["coverage"]["decision"]["state"], "fail")
            self.assertEqual(feature["minimum_directional_scale_decision"]["state"], "pass")
            self.assertEqual(feature["maximum_motion_smear_decision"]["state"], "pass")
            self.assertEqual(result["focus_grid"]["visible_fraction_whole_target"]["value"], .75)
        for a, b in zip(stub["focus_grid"]["samples"], production["focus_grid"]["samples"]):
            self.assertEqual(a["target_mm"], b["target_mm"])
            self.assertEqual(a["pixel_full"]["value"], b["pixel_full"]["value"])
            self.assertEqual(a["pixel_active"]["value"], b["pixel_active"]["value"])
