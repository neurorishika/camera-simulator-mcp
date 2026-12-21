from copy import deepcopy
import json
from pathlib import Path
import unittest

from tests.test_geometry_contract import FIXTURE_PATH

try:
    from jsonschema import Draft202012Validator
except ModuleNotFoundError:
    Draft202012Validator = None

SCHEMA_DIR = Path(__file__).parent.parent / "schemas" / "v1"


@unittest.skipIf(Draft202012Validator is None, "Install jsonschema to verify the wire schemas.")
class SchemaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.request = json.loads(FIXTURE_PATH.read_text())["request"]
        cls.validators = {}
        for name in ("request", "response"):
            schema = json.loads((SCHEMA_DIR / f"{name}.schema.json").read_text())
            Draft202012Validator.check_schema(schema)
            cls.validators[name] = Draft202012Validator(schema)

    def test_fixture_and_partial_image_circle(self):
        self.validators["request"].validate(self.request)
        partial = deepcopy(self.request)
        partial["image_circle"] = {"diameter_mm": 10}
        self.validators["request"].validate(partial)

    def test_calibration_without_evidence_can_return_partial_results(self):
        candidate = deepcopy(self.request)
        candidate["optics"] = {
            "mode": "calibrated",
            "intrinsics": {"fx_px": 20, "fy_px": 20, "cx_px": 4.5, "cy_px": 3.5},
            "projection_center_camera_mm": [0, 0, 2],
            "camera_to_calibration_euler_xyz_rad": [0, 0, 0],
        }
        self.validators["request"].validate(candidate)

    def test_rejects_unknown_version_and_fields(self):
        candidate = deepcopy(self.request)
        candidate["schema_version"] = "2.0"
        self.assertFalse(self.validators["request"].is_valid(candidate))
        candidate["schema_version"] = "1.0"
        candidate["camera"]["pixel_pitch_um"] = 10
        self.assertFalse(self.validators["request"].is_valid(candidate))

    def test_rejects_missing_pivot(self):
        candidate = deepcopy(self.request)
        candidate["optics"] = {
            "mode": "conventional_physical",
            "anchor": {"kind": "nominal", "effective_focal_length_mm": 25},
            "spacing": {"kind": "explicit_net_change", "added_mm": 5},
            "lens_pose": {"shift_xy_mm": [2, 0], "tilt_xy_rad": [0, .1]},
        }
        self.assertFalse(self.validators["request"].is_valid(candidate))
        candidate["optics"]["lens_pose"]["pivot"] = "effective_principal_point"
        self.validators["request"].validate(candidate)

    def test_rejects_conflicting_spacing_members(self):
        candidate = deepcopy(self.request)
        candidate["optics"] = {
            "mode": "conventional_physical",
            "anchor": {"kind": "measured", "effective_focal_length_mm": 25},
            "lens_pose": {"shift_xy_mm": [0, 0], "tilt_xy_rad": [0, 0],
                          "pivot": "effective_principal_point"},
            "spacing": {
                "kind": "explicit_net_change", "added_mm": 5,
                "baseline": {"kind": "nominal_zero_error"},
            },
        }
        self.assertFalse(self.validators["request"].is_valid(candidate))

    def test_mcp_output_schema_declares_object_root(self):
        self.assertEqual(self.validators["response"].schema["type"], "object")

    def test_error_envelope(self):
        response = {
            "schema_version": "1.0",
            "status": "error",
            "errors": [{
                "path": "/optics/lens_pose/pivot",
                "code": "schema_violation",
                "message": "Specify the effective principal point.",
            }],
        }
        self.validators["response"].validate(response)
        response["errors"][0]["path"] = "optics.lens_pose.pivot"
        self.assertFalse(self.validators["response"].is_valid(response))

    def test_success_envelope_for_partial_geometry(self):
        missing = {"state": "unavailable", "reason": {
            "code": "configuration_unverified", "detail": "Calibration evidence is absent.",
        }}
        unknown = {"state": "indeterminate", "reason": {
            "code": "bound_unavailable", "detail": "A required measurement is unavailable.",
        }}
        config = self.request["candidate_configuration"]
        result = {
            "model": "calibrated",
            "configuration": config,
            "reference": self.request["reference"],
            "frames": {
                "camera": "physical_sensor_center_x_right_y_down_z_scene",
                "image": "upright_full_sensor_integer_pixel_centers",
                "crop": "full_sensor_top_left_pixel_center_offset",
                "target": "chart_center_u_right_v_down",
                "time": "seconds_since_exposure_start",
            },
            "units": {"length": "mm", "time": "s", "angle": "rad", "image": "px",
                      "directional_scale": "px/mm"},
            "provenance": self.request["provenance"],
            "decision_scope": {"kind": "single_configuration"},
            "constraints": [],
            "mount": dict.fromkeys(
                ("nominal_thread_match", "camera_nominal_flange_mm",
                 "lens_nominal_flange_requirement_mm", "installed_spacing_mm",
                 "actual_nominal_flange_mm", "registration_error_mm",
                 "reference_registration_error_mm", "applied_axial_change_mm"),
                missing,
            ),
            **dict.fromkeys((
                "distortion_applied", "field_of_view_at_target_plane_mm", "active_frame_margins_px",
                "best_focus_plane", "best_focus_target_intersection", "whole_target_visible_fraction_bounds",
                "whole_target_visible_and_in_focus_fraction_bounds",
            ), missing),
            "front_lens_proxy_applied": [],
            "whole_active_sensor_image_circle": {"minimum_margin_mm": missing, "decision": unknown},
            "focus_grid": {
                "size": [1, 1], "time_s": 0, "ordering": "row_major_from_negative_v_then_negative_u",
                "weighting": "equal_area_target_cell_centers", "coverage_limits_evaluated": [],
                "samples": [{"target_mm": [0, 0], "time_s": 0, "pixel_full": missing,
                             "pixel_active": missing, "visibility": unknown,
                             "defocus_diameter_px": missing}],
                **dict.fromkeys(("visible_fraction_whole_target",
                                 "visible_and_in_focus_fraction_whole_target",
                                 "in_focus_fraction_of_visible"), missing),
            },
            "whole_target_visibility_decision": unknown,
            "whole_target_focus_decision": unknown,
            "features": [],
            "assembly_decision": unknown,
            "render": dict.fromkeys(("active_frame_png", "native_crop_png", "focus_overlay_png"), missing),
        }
        response = {"schema_version": "1.0", "status": "ok", "result": result}
        self.validators["response"].validate(response)
        result["assembly_decision"] = {"state": "pass", "basis": "samples"}
        self.assertFalse(self.validators["response"].is_valid(response))
        result["assembly_decision"] = unknown

        witness = {
            "target_mm": [.5, 0], "time_s": 1, "value": -1, "parameters": [],
            "enclosure": {"minimum": -1, "maximum": -1},
        }
        counterexample = {"kind": "metric", "metric": "active_frame_margin_px", "witness": witness}
        result["features"].append({
            "id": "moving-clipped",
            "requirements": {"visibility": True},
            "coverage": {
                "active_frame_margin_px": missing,
                "image_circle_margin_mm": missing,
                "working_range_margin_mm": missing,
                "decision": unknown,
            },
            **dict.fromkeys(("minimum_directional_scale_px_per_mm",
                             "maximum_defocus_diameter_px", "maximum_motion_smear_px"), missing),
            **dict.fromkeys(("minimum_directional_scale_decision", "maximum_defocus_decision",
                             "maximum_motion_smear_decision", "joint_decision"), unknown),
            "counterexamples": [counterexample],
        })
        self.validators["response"].validate(response)
        enclosure = witness.pop("enclosure")
        self.assertFalse(self.validators["response"].is_valid(response))
        witness["enclosure"] = enclosure
        counterexample["metric"] = "maximum_motion_smear_px"
        witness["value"] = 2
        witness["enclosure"] = {"minimum": 2, "maximum": 2}
        self.assertFalse(self.validators["response"].is_valid(response))
        witness["other_time_s"] = 0
        self.validators["response"].validate(response)

        image = {"state": "available", "validation": "diagnostic",
                 "provenance_paths": [], "assumption_paths": [],
                 "value": {"media_type": "image/png", "content_id": "preview",
                           "size_px": [5, 6], "origin_full_px": [2, 1]}}
        result["render"]["active_frame_png"] = image
        self.assertFalse(self.validators["response"].is_valid(response))
        image["value"]["motion_sample_count"] = 4
        self.validators["response"].validate(response)
        overlay = deepcopy(image)
        overlay["value"].pop("motion_sample_count")
        overlay["value"]["content_id"] = "overlay"
        result["render"]["focus_overlay_png"] = overlay
        self.assertFalse(self.validators["response"].is_valid(response))
        overlay["value"]["focus_grid_time_s"] = 0
        self.validators["response"].validate(response)

    def test_reference_mount_is_independent_of_spacing_strategy(self):
        candidate = deepcopy(self.request)
        candidate["reference"]["mount"] = {
            "camera_mount": "CS", "lens_mount": "C", "installed_spacing_mm": 5,
        }
        self.validators["request"].validate(candidate)
        candidate["target"]["position_z"]["value_mm"] = 120
        candidate["reference"]["fixed_quantities"].remove("axial_spacing")
        candidate["mount"] = {"camera_mount": "CS", "lens_mount": "C", "installed_spacing_mm": 6}
        candidate["candidate_configuration"]["spacing_setting_id"] = "CS-with-6-mm-ring"
        candidate["reference"]["configuration"]["spacing_setting_id"] = "CS-with-5-mm-ring"
        candidate["optics"] = {
            "mode": "conventional_physical",
            "anchor": {
                "kind": "measured", "effective_focal_length_mm": 10, "rear_principal_distance_mm": 11,
                "applicability": {"configuration": candidate["reference"]["configuration"],
                                  "evidence": "Effective geometry of the reference with the 5 mm ring."},
            },
            "lens_pose": {"shift_xy_mm": [0, 0], "tilt_xy_rad": [0, 0],
                          "pivot": "effective_principal_point"},
            "spacing": {"kind": "explicit_net_change", "added_mm": 1},
        }
        self.validators["request"].validate(candidate)
        # Both numbers have valid wire shape. Semantic validation must reject +2 mm
        # against the 1 mm registration change for this same optical transition.
        candidate["optics"]["spacing"]["added_mm"] = 2
        self.validators["request"].validate(candidate)
        candidate["optics"]["spacing"] = {"kind": "mount_registration",
                                          "baseline": {"kind": "measured_reference"}}
        self.validators["request"].validate(candidate)
