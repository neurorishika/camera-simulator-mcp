"""Feature-matrix replay through the real MCP discovery and stdio tool path."""

import asyncio
from base64 import b64decode
from copy import deepcopy
from io import BytesIO
from math import asin, pi
import os
import sys
import unittest

import numpy as np
from mcp import Client, StdioServerParameters
from PIL import Image

from camera_simulator_mcp import simulate_assembly
from camera_simulator_mcp.validation import load_schema, validate_response
from tests.test_integration import ROOT, assembly_request, image_request
from tests.test_metrics_production import distorted_request
from tests.test_optics import physical
from tests.test_rendering import appearance, encode_image


def record(request, path, **extra):
    """Record the synthetic data as applicable to the candidate configuration."""
    request["provenance"].append({
        "path": path, "kind": "assumed", "source": "Analytical MCP acceptance fixture.",
        "applicable_configuration": deepcopy(request["candidate_configuration"]), **extra,
    })


def physical_request():
    request = physical()
    request["features"] = [{
        "id": "center", "start_target_mm": [0, 0], "end_target_mm": [1, 0],
        "requirements": {"visibility": True},
    }]
    request["coverage"]["require_working_range"] = False
    return request


def cases():
    """Yield a request and independently expected envelope paths for each feature."""
    request = assembly_request()
    yield "telecentric-motion", request, {
        "/result/assembly_decision/state": "fail",
        "/result/features/0/coverage/decision/state": "fail",
        "/result/features/0/minimum_directional_scale_decision/state": "pass",
        "/result/features/0/maximum_motion_smear_px/extremum_interval/maximum": 2,
        "/result/focus_grid/visible_fraction_whole_target/value": .75,
    }
    for duration, velocity, smear in ((.25, 1, .5), (1, 0, 0), (0, 1, 0)):
        request = assembly_request()
        request["exposure"].update(duration_s=duration, velocity_target_mm_per_s=[velocity, 0])
        yield f"motion-{duration}s-{velocity}mm-s", request, {
            "/result/features/0/coverage/decision/state": "pass",
            "/result/features/0/maximum_motion_smear_px/extremum_interval/maximum": smear,
        }
    for z, state in ((12, "pass"), (13, "fail")):
        request = assembly_request()
        request["exposure"]["duration_s"] = 0
        request["target"]["position_z"]["value_mm"] = z
        yield f"telecentric-range-{z}mm", request, {"/result/features/0/coverage/decision/state": state}

    for path, limits, state, metric_state in (
        ("/target/position_z/value_mm", [9, 11], "pass", "bounded"),
        ("/target/position_z/value_mm", [10, 13], "indeterminate", "bounded"),
        ("/target/rotation_xyz_rad/2", [-.25, .25], "indeterminate", "sampled"),
    ):
        request = assembly_request()
        request["exposure"]["duration_s"] = 0
        record(request, path, bounds=dict(zip(("minimum", "maximum"), limits, strict=True)))
        metric = "active_frame_margin_px" if "rotation" in path else "working_range_margin_mm"
        yield f"uncertainty-{metric}-{limits[1]}", request, {
            "/result/features/0/coverage/decision/state": state,
            f"/result/features/0/coverage/{metric}/state": metric_state,
        }

    request = physical_request()
    yield "centered-effective-stack", request, {
        "/result/best_focus_target_intersection/value/kind": "coincident",
        "/result/field_of_view_at_target_plane_mm/value": [8, 8],
    }
    request = physical_request()
    blur_model = request["optics"]
    blur_model.pop("mode")
    blur_model["max_projection_difference_px"] = 1e-9
    request["optics"] = {
        "mode": "calibrated", "physical_blur_model": blur_model,
        "intrinsics": {"fx_px": 3125, "fy_px": 3125, "cx_px": 99.5, "cy_px": 99.5},
        "projection_center_camera_mm": [0, 0, 31.25],
        "camera_to_calibration_euler_xyz_rad": [0, 0, 0],
        "applicability": {"configuration": request["candidate_configuration"], "evidence": "Fixture."},
    }
    yield "calibrated-with-compatible-physical-blur", request, {
        "/result/best_focus_target_intersection/value/kind": "coincident",
        "/result/field_of_view_at_target_plane_mm/value": [8, 8],
    }
    request = physical_request()
    request["target"]["rotation_xyz_rad"] = [0, pi/6, 0]
    request["optics"]["lens_pose"]["shift_xy_mm"] = [2, 0]
    request["optics"]["lens_pose"]["tilt_xy_rad"] = [0, asin(7/25)]
    yield "target-tilt-lens-shift-and-tilt", request, {
        "/result/best_focus_target_intersection/value/kind": "segment",
        "/result/active_frame_margins_px/state": "available",
    }
    request = physical_request()
    request["target"]["position_z"]["value_mm"] = 131.25
    request["features"][0]["requirements"]["maximum_defocus_diameter_px"] = 10
    request["coverage"].update(maximum_defocus_diameter_px=10, minimum_visible_and_in_focus_fraction=.25)
    yield "defocus-estimate-with-release-gate", request, {
        "/result/features/0/maximum_defocus_diameter_px/validation": "unvalidated",
        "/result/features/0/maximum_defocus_decision/state": "unavailable",
        "/result/whole_target_focus_decision/state": "indeterminate",
    }
    request = physical_request()
    request["optics"]["anchor"].pop("rear_principal_distance_mm")
    distance = {"value_mm": 125, "reference": "front_lens_proxy"}
    request["optics"]["anchor"]["focus_distance"] = distance
    request["target"]["position_z"] = distance
    yield "working-distance-proxy", request, {
        "/result/front_lens_proxy_applied": ["/optics/anchor/focus_distance", "/target/position_z"],
    }
    request = assembly_request()
    request["optics"] = {"mode": "reference_plane", "framing": {
        "at_distance": deepcopy(request["target"]["position_z"]),
        "scale": {"kind": "field_of_view", "axis": "horizontal", "extent_mm": 5},
        "full_sensor_center_px": [4.5, 3.5],
        "applicability": {"configuration": request["candidate_configuration"], "evidence": "Fixture."},
    }}
    yield "reference-plane-framing", request, {"/result/field_of_view_at_target_plane_mm/value": [2.5, 3.]}
    different_plane = deepcopy(request)
    different_plane["target"]["position_z"]["value_mm"] += 1
    yield "reference-scale-away-from-measured-plane", different_plane, {
        "/result/field_of_view_at_target_plane_mm/reason/code": "unsupported_combination",
    }

    for camera, lens, spacing, registration in (
        ("C", "C", 0, 0), ("CS", "CS", 0, 0), ("CS", "C", 0, -5), ("CS", "C", 5, 0), ("C", "CS", 0, 5),
    ):
        request = assembly_request()
        request["mount"] = {"camera_mount": camera, "lens_mount": lens, "installed_spacing_mm": spacing}
        record(request, "/mount")
        yield f"mount-{camera}-{lens}-{spacing}mm", request, {
            "/result/mount/nominal_thread_match/value": True,
            "/result/mount/registration_error_mm/value": registration,
        }
    for spacing, change in ((5, 0), (0, -5)):
        request = physical_request()
        request["reference"]["mount"] = {
            "camera_mount": "CS", "lens_mount": "C", "installed_spacing_mm": 5,
        }
        request["mount"] = {**request["reference"]["mount"], "installed_spacing_mm": spacing}
        request["optics"]["spacing"] = {"kind": "mount_registration", "baseline": {"kind": "measured_reference"}}
        if change:
            request["reference"]["configuration"] = deepcopy(request["reference"]["configuration"])
            request["reference"]["fixed_quantities"].remove("axial_spacing")
            request["candidate_configuration"]["spacing_setting_id"] = "candidate-without-ring"
            for item in request["provenance"]:
                item["applicable_configuration"] = deepcopy(request["candidate_configuration"])
        record(request, "/mount")
        record(request, "/reference/mount")
        request["provenance"][-1]["applicable_configuration"] = request["reference"]["configuration"]
        yield f"measured-ring-{spacing}mm", request, {
            "/result/mount/reference_registration_error_mm/value": 0,
            "/result/mount/applied_axial_change_mm/value": change,
        }
        if change:
            conflict = deepcopy(request)
            conflict["optics"]["spacing"] = {"kind": "explicit_net_change", "added_mm": 0}
            yield "conflicting-explicit-ring-change", conflict, {
                "/errors/0/path": "/optics/spacing/added_mm",
                "/errors/0/code": "inconsistent_input",
            }

    for known in (False, True):
        request = physical_request()
        request["optics"]["lens_pose"]["shift_xy_mm"] = [2, 0]
        request["image_circle"] = {"diameter_mm": 3}
        if known:
            request["image_circle"].update(center_camera_mm=[0, 0, 0], normal_camera=[0, 0, 1],
                                           sensor_mapping={"kind": "coplanar"},
                                           applicability={"configuration": request["candidate_configuration"], "evidence": "Fixture."})
        request["constraints"] = [
            {"id": "travel", "required": True, "quantity": "lens_shift_x_mm",
             "allowed": {"minimum": -1, "maximum": 1}},
            {"id": "spacer", "required": True, "quantity": "installed_spacing_mm",
             "allowed": {"minimum": 0, "maximum": 1}},
        ]
        record(request, "/image_circle")
        record(request, "/constraints")
        yield f"circle-{'known' if known else 'unknown'}-with-constraints", request, {
            "/result/whole_active_sensor_image_circle/minimum_margin_mm/state": "available" if known else "unavailable",
            "/result/mount/nominal_thread_match/state": "unavailable",
            "/result/constraints/0/status": "exceeded",
            "/result/constraints/1/status": "unknown",
            "/result/assembly_decision/state": "fail",
        }

    for temporal in (False, True):
        request = distorted_request()
        if temporal:
            request["features"][0]["end_target_mm"] = [-5, .125]
            request["exposure"] = {"duration_s": 1, "velocity_target_mm_per_s": [10, 0]}
        yield f"distorted-{'temporal' if temporal else 'spatial'}-interior", request, {
            "/result/distortion_applied/value": True,
            "/result/features/0/coverage/decision/state": "fail",
        }
    request = distorted_request()
    request["optics"]["applicability"]["configuration"] = deepcopy(request["candidate_configuration"])
    request["reference"]["configuration"] = deepcopy(request["candidate_configuration"])
    request["reference"]["fixed_quantities"].remove("axial_spacing")
    request["candidate_configuration"]["spacing_setting_id"] = "changed"
    yield "stale-calibration", request, {
        "/result/distortion_applied/reason/code": "configuration_mismatch",
        "/result/assembly_decision/state": "indeterminate",
    }
    request = assembly_request()
    request["optics"] = {
        "mode": "centered_prescription", "elements": [{"kind": "thin_lens", "focal_length_mm": 25}],
        "applicability": {"configuration": request["candidate_configuration"], "evidence": "Fixture."},
    }
    yield "prescription-mode-disabled", request, {
        "/result/field_of_view_at_target_plane_mm/reason/code": "capability_disabled",
    }

    request = image_request()
    yield "chart-preview-native-crop-and-overlay", request, {
        "/result/render/active_frame_png/value/size_px": [5, 6],
        "/result/render/native_crop_png/value/size_px": [3, 2],
        "/result/render/native_crop_png/value/origin_full_px": [3, 3],
        "/result/render/focus_overlay_png/state": "available",
    }
    for format in ("PNG", "JPEG"):
        request = image_request()
        request["target"]["appearance"] = appearance(
            encode_image(np.array([[10, 50], [100, 200]], dtype=np.uint8), format),
            f"image/{format.lower()}",
        )
        yield f"uploaded-{format.lower()}", request, {"/result/render/active_frame_png/state": "available"}
    for mode in ("data_only", "images"):
        request = image_request()
        request["target"]["appearance"] = appearance(b"invalid PNG")
        if mode == "data_only":
            request["render"] = {"mode": mode}
        expected = {"/status": "ok"} if mode == "data_only" else {"/errors/0/code": "invalid_image"}
        yield f"malformed-image-{mode}", request, expected
    request = image_request()
    request["camera"]["full_size_px"] = [4097, 1024]
    request["camera"].pop("active_crop")
    request["render"].pop("native_crop")
    yield "render-pixel-ceiling", request, {"/result/render/active_frame_png/reason/code": "limit_reached"}
    request = image_request()
    request["render"]["max_motion_samples"] = 33
    yield "render-sample-ceiling", request, {"/errors/0/path": "/render/max_motion_samples"}
    request = image_request()
    request["render"]["native_crop"]["origin_px"] = [5, 6]
    yield "render-crop-outside-active-frame", request, {"/errors/0/path": "/render/native_crop"}

    for label, field, value, path in (
        ("unsupported-version", "schema_version", "2.0", "/schema_version"),
        ("invalid-pixel-pitch", "camera", {"full_size_px": [10, 8], "pixel_pitch_mm": 0}, "/camera/pixel_pitch_mm"),
        ("unknown-render-mode", "render", {"mode": "video"}, "/render/mode"),
    ):
        request = assembly_request()
        request[field] = value
        yield label, request, {"/errors/0/path": path}


def read_path(value, path):
    for segment in path.lstrip("/").split("/"):
        value = value[int(segment)] if isinstance(value, list) else value[segment]
    return value


class McpAcceptanceTest(unittest.TestCase):
    def test_feature_matrix_over_stdio(self):
        command = os.getenv("CAMERA_SIMULATOR_MCP_EXECUTABLE")
        launch = StdioServerParameters(
            command=command or sys.executable,
            args=[] if command else ["-m", "camera_simulator_mcp.server"],
            cwd=ROOT,
        )

        async def run(protocol):
            async with Client(launch, mode=protocol, read_timeout_seconds=30) as client:
                tools = (await client.list_tools()).tools
                self.assertEqual([tool.name for tool in tools], ["simulate_assembly"])
                self.assertEqual(tools[0].input_schema, load_schema("request"))
                self.assertEqual(tools[0].output_schema, load_schema("response"))
                for label, request, expected in cases():
                    with self.subTest(case=label):
                        native = await client.call_tool("simulate_assembly", request)
                        payload = native.structured_content
                        validate_response(payload)
                        self.assertEqual(bool(native.is_error), payload["status"] == "error")
                        for path, wanted in expected.items():
                            self.assertEqual(read_path(payload, path), wanted, path)
                        direct = simulate_assembly(request)
                        self.assertEqual(payload, direct.structured)
                        images = [b64decode(block.data, validate=True) for block in native.content if block.type == "image"]
                        self.assertEqual(images, [artifact.png for artifact in direct.images])
                        if label == "chart-preview-native-crop-and-overlay":
                            self.assertEqual(len(images), 3)
                            with Image.open(BytesIO(images[0])) as frame, Image.open(BytesIO(images[1])) as crop:
                                self.assertEqual(frame.crop((1, 2, 4, 4)).tobytes(), crop.tobytes())
        for protocol in ("legacy", "2026-07-28"):
            with self.subTest(protocol=protocol):
                asyncio.run(run(protocol))
