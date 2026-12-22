import asyncio
from base64 import b64decode
from copy import deepcopy
from importlib.util import find_spec
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

from camera_simulator_mcp import simulate_assembly
from camera_simulator_mcp.validation import MAX_REQUEST_BYTES, load_schema, validate_request, validate_response
from tests.test_geometry_contract import FIXTURE_PATH, assert_shared_geometry_contract

ROOT = Path(__file__).resolve().parents[1]
HAS_ENGINE = all(find_spec(f"camera_simulator_mcp.{name}") for name in ("geometry", "metrics", "rendering"))


def assembly_request():
    return json.loads(FIXTURE_PATH.read_text())["request"]


def image_request():
    request = assembly_request()
    request["render"] = {
        "mode": "images", "max_motion_samples": 4, "focus_overlay": True,
        "native_crop": {"origin_px": [1, 2], "size_px": [3, 2]},
    }
    return request


def calibrated_request():
    request = assembly_request()
    request["candidate_configuration"]["optical_train_id"] = "documented-calibrated-camera"
    config = request["candidate_configuration"]
    request["camera"] = {
        "full_size_px": [200, 200], "pixel_pitch_mm": .01,
        "active_crop": {"origin_px": [50, 137], "size_px": [100, 10]},
    }
    request["optics"] = {
        "mode": "calibrated",
        "intrinsics": {"fx_px": 50, "fy_px": 50, "cx_px": 100, "cy_px": 100},
        "distortion": {"k1": 1, "k2": 0, "k3": 0, "p1": .05, "p2": .01},
        "projection_center_camera_mm": [0, 0, 0],
        "camera_to_calibration_euler_xyz_rad": [0, 0, 0],
        "applicability": {"configuration": deepcopy(config), "evidence": "Analytical integration fixture."},
    }
    request["target"]["size_mm"] = [120, 120]
    request["target"]["position_z"]["value_mm"] = 100
    request["exposure"] = {"duration_s": 0, "velocity_target_mm_per_s": [0, 0]}
    request["features"] = [{
        "id": "warped-interior-outside", "start_target_mm": [-50, 50], "end_target_mm": [50, 50],
        "requirements": {"visibility": True},
    }]
    request["coverage"]["require_working_range"] = False
    request["reference"]["configuration"] = deepcopy(config)
    for record in request["provenance"]:
        record["applicable_configuration"] = deepcopy(config)
    return request


class RequestIntegrationTest(unittest.TestCase):
    def assert_input_error(self, request, path, code):
        result = simulate_assembly(request)
        self.assertEqual(result.structured["status"], "error")
        errors = [(issue["path"], issue["code"]) for issue in result.structured["errors"]]
        self.assertIn((path, code), errors)
        self.assertEqual(result.images, ())

    def test_request_errors_list_valid_selectors_for_agent_recovery(self):
        request = assembly_request()
        request["reference"]["fixed_quantities"] = ["camera_position"]
        request["optics"]["mode"] = "thin_lens"
        request["target"]["appearance"] = {}
        request["render"] = {"mode": "preview"}
        errors = {
            item["path"]: item["message"]
            for item in simulate_assembly(request).structured["errors"]
        }
        for path, valid_value in (
            ("/reference/fixed_quantities/0", "camera_pose"),
            ("/optics/mode", "conventional_physical"),
            ("/target/appearance/kind", "builtin"),
            ("/render/mode", "images"),
        ):
            self.assertIn(valid_value, errors[path])

    def test_duplicate_json_keys_and_nonfinite_values(self):
        request = json.dumps(assembly_request())
        duplicate = request.replace('"pixel_pitch_mm": 0.01', '"pixel_pitch_mm": 0.01, "pixel_pitch_mm": 0.02')
        self.assert_input_error(duplicate, "/camera/pixel_pitch_mm", "duplicate_key")
        nonfinite = request.replace('"pixel_pitch_mm": 0.01', '"pixel_pitch_mm": 1e309')
        self.assert_input_error(nonfinite, "/camera/pixel_pitch_mm", "non_finite_number")
        self.assert_input_error(b" " * (MAX_REQUEST_BYTES + 1), "", "limit_reached")

    def test_units_and_explicit_pivot_paths(self):
        request = assembly_request()
        request["camera"]["pixel_pitch_um"] = request["camera"].pop("pixel_pitch_mm") * 1000
        self.assert_input_error(request, "/camera/pixel_pitch_um", "schema_violation")
        request = assembly_request()
        request["optics"] = {
            "mode": "conventional_physical",
            "anchor": {"kind": "nominal", "effective_focal_length_mm": 25},
            "spacing": {"kind": "unchanged"},
            "lens_pose": {"shift_xy_mm": [1, 0], "tilt_xy_rad": [0, .05]},
        }
        self.assert_input_error(request, "/optics/lens_pose/pivot", "schema_violation")

    def test_invalid_feature_and_bounds(self):
        request = assembly_request()
        request["features"][0]["end_target_mm"] = [3, 0]
        self.assert_input_error(request, "/features/0/end_target_mm", "out_of_bounds")
        request = assembly_request()
        record = deepcopy(request["provenance"][0])
        record["path"] = "/target/position_z/value_mm"
        record["bounds"] = {"minimum": 11, "maximum": 12}
        request["provenance"].append(record)
        self.assert_input_error(request, "/provenance/6/bounds", "out_of_bounds")

    def test_integer_normalization_and_fixed_reference_mismatch(self):
        request = assembly_request()
        request["camera"]["full_size_px"] = [10.0, 8.0]
        normalized = validate_request(request)
        self.assertEqual(normalized["camera"]["full_size_px"], [10, 8])
        self.assertIs(type(normalized["camera"]["full_size_px"][0]), int)
        self.assertIs(type(request["camera"]["full_size_px"][0]), float)
        request["candidate_configuration"]["spacing_setting_id"] = "different"
        self.assert_input_error(request, "/candidate_configuration/spacing_setting_id", "inconsistent_input")

    def test_out_of_sensor_crop_and_incomplete_provenance(self):
        request = assembly_request()
        request["camera"]["active_crop"]["origin_px"] = [8, 1]
        self.assert_input_error(request, "/camera/active_crop", "out_of_bounds")
        request = assembly_request()
        request["provenance"].pop(0)
        self.assert_input_error(request, "/camera/full_size_px/0", "invalid_reference")


@unittest.skipUnless(HAS_ENGINE, "Run after geometry, metrics, and renderer are composed.")
class EngineIntegrationTest(unittest.TestCase):
    def test_production_parity(self):
        from camera_simulator_mcp.geometry import prepare_geometry
        assert_shared_geometry_contract(self, prepare_geometry)

    def test_repeatability_render_metrics_and_native_crop(self):
        data = simulate_assembly(assembly_request())
        rendered = simulate_assembly(image_request())
        self.assertEqual(rendered.structured["status"], "ok")
        self.assertEqual(rendered, simulate_assembly(image_request()))
        self.assertEqual(data, simulate_assembly(assembly_request()))
        self.assertFalse(data.images)
        numeric_data = dict(data.structured["result"])
        numeric_rendered = dict(rendered.structured["result"])
        numeric_data.pop("render")
        image_metadata = numeric_rendered.pop("render")
        self.assertEqual(numeric_data, numeric_rendered)
        self.assertEqual(data.structured["result"]["features"][0]["coverage"]["decision"]["state"], "fail")

        active, crop, overlay = (Image.open(BytesIO(item.png)) for item in rendered.images)
        self.assertEqual((active.size, crop.size, overlay.size), ((5, 6), (3, 2), (5, 6)))
        self.assertEqual(crop.tobytes(), active.crop((1, 2, 4, 4)).tobytes())
        self.assertEqual(image_metadata["native_crop_png"]["value"]["origin_full_px"], [3, 3])
        self.assertEqual(image_metadata["focus_overlay_png"]["value"]["focus_grid_time_s"], 0)

    def test_data_only_skips_malformed_image(self):
        request = assembly_request()
        request["target"]["appearance"] = {"kind": "image", "media_type": "image/png", "data_base64": "~"}
        self.assertEqual(simulate_assembly(request).structured["status"], "ok")
        request["render"] = image_request()["render"]
        response = simulate_assembly(request)
        self.assertEqual(response.structured["status"], "error")
        self.assertEqual(response.structured["errors"][0]["code"], "invalid_image")

    def test_distorted_interior_and_stale_calibration(self):
        from camera_simulator_mcp.geometry import prepare_geometry
        from camera_simulator_mcp.geometry_contract import Known

        request = calibrated_request()
        geometry = prepare_geometry(request)
        left = geometry.evaluate_point((-50, 50), 0)
        right = geometry.evaluate_point((50, 50), 0)
        interior = geometry.evaluate_point((0, 50), 0)
        for point in (left, right, interior):
            self.assertIsInstance(point.projection, Known)
        for point, expected_xy in zip((left, right, interior),
                                      ((61.75, 139.75), (139.25, 140.25), (100.125, 133.125)), strict=True):
            for actual, expected in zip(point.projection.value.full_px, expected_xy, strict=True):
                self.assertAlmostEqual(actual, expected)
        self.assertGreater(left.active_frame_margin_px.value, 0)
        self.assertGreater(right.active_frame_margin_px.value, 0)
        self.assertLess(interior.active_frame_margin_px.value, 0)
        jacobian = interior.projection.value.jacobian_px_per_mm.value
        self.assertAlmostEqual(jacobian[0][0], .65)
        self.assertAlmostEqual(jacobian[1][0], .005)
        request["target"]["appearance"]["pattern"] = "edge"
        request["render"] = {"mode": "images", "max_motion_samples": 1, "focus_overlay": False}
        rendered = simulate_assembly(request)
        self.assertEqual(len(rendered.images), 1)
        with Image.open(BytesIO(rendered.images[0].png)) as frame:
            self.assertEqual(frame.size, (100, 10))
            self.assertEqual(frame.getpixel((12, 3)), 0)
            self.assertEqual(frame.getpixel((89, 3)), 255)
        response = rendered.structured
        self.assertEqual(response["status"], "ok")
        self.assertNotEqual(response["result"]["features"][0]["coverage"]["decision"]["state"], "pass")
        self.assertTrue(response["result"]["distortion_applied"]["value"])

        request["candidate_configuration"]["spacing_setting_id"] = "changed-after-calibration"
        request["reference"]["fixed_quantities"].remove("axial_spacing")
        request["mount"] = {"camera_mount": "CS", "lens_mount": "C", "installed_spacing_mm": 5}
        request["provenance"].append({
            "path": "/mount", "kind": "measured", "source": "Analytical spacer case.",
            "applicable_configuration": deepcopy(request["candidate_configuration"]),
        })
        stale = simulate_assembly(request).structured
        self.assertEqual(stale["status"], "ok")
        self.assertEqual(stale["result"]["distortion_applied"]["state"], "unavailable")
        self.assertEqual(stale["result"]["mount"]["registration_error_mm"]["value"], 0)

    def test_measured_ring_change_conflict_and_partial_image_circle(self):
        request = calibrated_request()
        request["camera"].pop("active_crop")
        request["reference"]["fixed_quantities"].remove("axial_spacing")
        request["reference"]["mount"] = {"camera_mount": "CS", "lens_mount": "C", "installed_spacing_mm": 5}
        request["candidate_configuration"]["spacing_setting_id"] = "after-six-mm-ring"
        reference = request["reference"]["configuration"]
        request["mount"] = {"camera_mount": "CS", "lens_mount": "C", "installed_spacing_mm": 6}
        request["image_circle"] = {"diameter_mm": 10}
        request["optics"] = {
            "mode": "conventional_physical",
            "anchor": {
                "kind": "measured", "effective_focal_length_mm": 10, "rear_principal_distance_mm": 11,
                "applicability": {"configuration": deepcopy(reference), "evidence": "Analytical fixture."},
            },
            "spacing": {"kind": "explicit_net_change", "added_mm": 1},
            "lens_pose": {"shift_xy_mm": [.01, 0], "tilt_xy_rad": [0, 0],
                          "pivot": "effective_principal_point"},
        }
        request["target"]["size_mm"] = [4, 4]
        request["target"]["position_z"]["value_mm"] = 120
        request["features"] = [{
            "id": "circle-unknown", "start_target_mm": [-1, 0], "end_target_mm": [1, 0],
            "requirements": {"visibility": True, "image_circle": True},
        }]
        for path, configuration in (("/mount", request["candidate_configuration"]),
                                    ("/reference/mount", reference),
                                    ("/image_circle", request["candidate_configuration"])):
            request["provenance"].append({
                "path": path, "kind": "assumed", "source": "Analytical fixture.",
                "applicable_configuration": deepcopy(configuration),
            })
        response = simulate_assembly(request).structured
        self.assertEqual(response["status"], "ok")
        result = response["result"]
        self.assertEqual(result["mount"]["reference_registration_error_mm"]["value"], 0)
        self.assertEqual(result["mount"]["registration_error_mm"]["value"], 1)
        self.assertEqual(result["mount"]["applied_axial_change_mm"]["value"], 1)
        self.assertEqual(result["features"][0]["coverage"]["decision"]["state"], "indeterminate")
        self.assertEqual(result["features"][0]["coverage"]["image_circle_margin_mm"]["state"],
                         "unavailable")
        self.assertEqual(result["active_frame_margins_px"]["state"], "available")
        request["optics"]["spacing"]["added_mm"] = 2
        conflict = simulate_assembly(request).structured
        self.assertEqual(conflict["status"], "error")
        self.assertEqual(conflict["errors"][0]["path"], "/optics/spacing/added_mm")
        self.assertEqual(conflict["errors"][0]["code"], "inconsistent_input")

    def test_release_capabilities(self):
        request = assembly_request()
        request["features"][0]["requirements"]["maximum_defocus_diameter_px"] = 10
        request["coverage"]["maximum_defocus_diameter_px"] = 10
        request["coverage"]["minimum_visible_and_in_focus_fraction"] = .25
        result = simulate_assembly(request).structured["result"]
        self.assertIn(result["features"][0]["maximum_defocus_decision"]["state"],
                      ("indeterminate", "unavailable"))
        self.assertIn(result["whole_target_focus_decision"]["state"], ("indeterminate", "unavailable"))

        request["optics"] = {
            "mode": "centered_prescription",
            "elements": [{"kind": "thin_lens", "focal_length_mm": 25}],
            "applicability": {"configuration": request["candidate_configuration"], "evidence": "Synthetic."},
        }
        disabled = simulate_assembly(request).structured
        self.assertEqual(disabled["status"], "ok")
        self.assertEqual(disabled["result"]["field_of_view_at_target_plane_mm"]["state"], "unavailable")

    def test_stdio_structured_results_images_and_concurrent_calls(self):
        async def run():
            server = StdioServerParameters(
                command=sys.executable, args=["-m", "camera_simulator_mcp.server"], cwd=ROOT,
            )
            async with stdio_client(server) as (read, write):
                async with ClientSession(read, write, read_timeout_seconds=20) as client:
                    initialized = await client.initialize()
                    self.assertEqual(initialized.server_info.name, "camera-simulator-mcp")
                    listing = await client.list_tools()
                    self.assertEqual(len(listing.tools), 1)
                    tool = listing.tools[0]
                    self.assertEqual(tool.name, "simulate_assembly")
                    self.assertEqual(tool.input_schema, load_schema("request"))
                    self.assertEqual(tool.output_schema, load_schema("response"))

                    rendered = image_request()
                    independent = assembly_request()
                    independent["exposure"]["velocity_target_mm_per_s"] = [0, 0]
                    a, b = await asyncio.gather(
                        client.call_tool(tool.name, rendered), client.call_tool(tool.name, independent),
                    )
                    self.assertFalse(a.is_error)
                    self.assertFalse(b.is_error)
                    validate_response(a.structured_content)
                    self.assertEqual(a.structured_content, simulate_assembly(rendered).structured)
                    self.assertEqual(b.structured_content, simulate_assembly(independent).structured)
                    image_items = [item for item in a.content if item.type == "image"]
                    self.assertEqual(len(image_items), 3)
                    for item, direct in zip(image_items, simulate_assembly(rendered).images, strict=True):
                        self.assertEqual(item.mime_type, "image/png")
                        self.assertEqual(b64decode(item.data), direct.png)
                    self.assertFalse(any(item.type == "image" for item in b.content))

        asyncio.run(run())


class StdioPreflightTest(unittest.TestCase):
    def test_duplicate_members_preserve_tool_error_path(self):
        async def run():
            process = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "camera_simulator_mcp.server",
                cwd=ROOT, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            async def exchange(line):
                process.stdin.write(line.encode("utf-8") + b"\n")
                await process.stdin.drain()
                response = await asyncio.wait_for(process.stdout.readline(), 15)
                if not response:
                    self.fail("MCP server closed stdout before responding.")
                return json.loads(response)

            try:
                response = await exchange(json.dumps({
                    "jsonrpc": "2.0", "id": 0, "method": "initialize",
                    "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                               "clientInfo": {"name": "legacy-stdio-test", "version": "1.0"}},
                }))
                self.assertEqual(response["result"]["serverInfo"]["name"], "camera-simulator-mcp")
                process.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
                parameters = json.dumps({
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "simulate_assembly", "arguments": assembly_request()},
                })
                duplicated = parameters.replace(
                    '"pixel_pitch_mm": 0.01', '"pixel_pitch_mm": 0.01, "pixel_pitch_mm": 0.02',
                )
                response = await exchange(duplicated)
                self.assertEqual(response["id"], 1)
                self.assertTrue(response["result"]["isError"])
                errors = response["result"]["structuredContent"]["errors"]
                self.assertEqual((errors[0]["path"], errors[0]["code"]),
                                 ("/camera/pixel_pitch_mm", "duplicate_key"))
            finally:
                process.stdin.close()
                try:
                    await asyncio.wait_for(process.communicate(), 3)
                except TimeoutError:
                    process.kill()
                    await process.communicate()

        asyncio.run(run())
