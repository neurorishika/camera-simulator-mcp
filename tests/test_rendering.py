"""Renderer acceptance cases against the frozen geometry stub."""

import base64
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import patch
import zlib

from jsonschema import Draft202012Validator
import numpy as np
from PIL import Image

from camera_simulator_mcp.geometry_contract import Crop, Known, Unavailable
from camera_simulator_mcp.image_input import ImageLimitReached, RenderInputError, decode_monochrome
from camera_simulator_mcp.rendering import render_images
from tests.geometry_stub import FixtureGeometry

_FIXTURE = Path(__file__).parent / "fixtures" / "telecentric_affine.json"


def fixture_request(*, duration=0, pattern="edge"):
    request = json.loads(_FIXTURE.read_text())["request"]
    request["exposure"]["duration_s"] = duration
    request["target"]["appearance"]["pattern"] = pattern
    request["render"] = {"mode": "images", "max_motion_samples": 8, "focus_overlay": False}
    return request


def image_array(image):
    with Image.open(BytesIO(image.png)) as opened:
        if opened.mode != "L" or opened.format != "PNG":
            raise AssertionError("Expected grayscale PNG output.")
        return np.array(opened)


def appearance(data, media_type="image/png"):
    return {
        "kind": "image",
        "data_base64": base64.b64encode(data).decode("ascii"),
        "media_type": media_type,
    }


def encode_image(pixels, image_format="PNG", **options):
    with BytesIO() as buffer, Image.fromarray(pixels) as image:
        image.save(buffer, format=image_format, **options)
        return buffer.getvalue()


def validate_render_metadata(result):
    response = json.loads((_FIXTURE.parents[2] / "schemas/v1/response.schema.json").read_text())
    render_schema = response["oneOf"][0]["properties"]["result"]["properties"]["render"]
    Draft202012Validator({**render_schema, "$defs": response["$defs"]}).validate(result.metadata)


class BlurAndCircleGeometry(FixtureGeometry):
    def evaluate_point(self, target_mm, time_s):
        result = super().evaluate_point(target_mm, time_s)
        return replace(
            result,
            defocus_diameter_px=Known(4.0, "diagnostic"),
            image_circle_margin_mm=Known(0.5 - target_mm[0], "diagnostic"),
        )


class RendererTests(unittest.TestCase):
    def test_uploaded_landmark_and_corner_crop_have_native_alignment(self):
        request = fixture_request()
        texture = np.zeros((8, 8), dtype=np.uint8)
        texture[2, 1], texture[6, 5], texture[4, 3] = 73, 191, 251
        request["target"]["appearance"] = appearance(encode_image(texture))
        request["render"]["native_crop"] = {"origin_px": [3, 4], "size_px": [2, 2]}
        result = render_images(FixtureGeometry(request), request)

        frame, crop = map(image_array, result.images)
        np.testing.assert_array_equal(frame, texture[1:7, 1:6])
        np.testing.assert_array_equal(crop, frame[4:6, 3:5])
        self.assertEqual([image.content_id for image in result.images], ["active_frame", "native_crop"])
        self.assertEqual(result.metadata["active_frame_png"]["value"]["origin_full_px"], [2, 1])
        self.assertEqual(result.metadata["native_crop_png"]["value"]["origin_full_px"], [5, 5])
        self.assertEqual(result.metadata["native_crop_png"]["value"]["size_px"], [2, 2])
        self.assertEqual(result.metadata["native_crop_png"]["value"]["motion_sample_count"], 1)
        validate_render_metadata(result)

    def test_motion_integrates_velocity_and_exposure_and_skips_static_work(self):
        for duration, velocity, expected, count in ((1, 1, 64, 8), (0.5, 1, 128, 8),
                                                    (0, 1, 255, 1), (1, 0, 255, 1)):
            with self.subTest(duration=duration, velocity=velocity):
                request = fixture_request(duration=duration)
                request["exposure"]["velocity_target_mm_per_s"] = [velocity, 0]
                result = render_images(FixtureGeometry(request), request)
                self.assertEqual(image_array(result.images[0])[2, 3], expected)
                self.assertEqual(result.metadata["active_frame_png"]["value"]["motion_sample_count"], count)

    def test_known_circle_clips_separately_and_geometric_diameter_softens_edge(self):
        request = fixture_request()
        sharp = image_array(render_images(FixtureGeometry(request), request).images[0])
        preview = image_array(render_images(BlurAndCircleGeometry(request), request).images[0])
        np.testing.assert_array_equal(sharp[:, 4], 255)
        np.testing.assert_array_equal(preview[:, 4], 0)
        self.assertTrue(np.all(preview[:, 2] > sharp[:, 2]))
        self.assertTrue(np.all(preview[:, 3] < sharp[:, 3]))

    def test_focus_overlay_uses_numeric_active_coordinates_at_t0(self):
        request = fixture_request(duration=1)
        request["render"]["focus_overlay"] = True
        request["coverage"]["maximum_defocus_diameter_px"] = 2
        geometry = FixtureGeometry(request)
        evaluation = geometry.evaluate_point((-0.25, 0.75), 0)
        projection = evaluation.projection.value
        grid = {
            "time_s": 0,
            "samples": [{
                "pixel_full": {"state": "available", "value": projection.full_px},
                "pixel_active": {"state": "available", "value": projection.active_px},
                "defocus_diameter_px": {
                    "state": "available", "value": 2, "validation": "bench_verified",
                },
                "visibility": {"state": "pass", "basis": "conservative_proof"},
            }],
        }
        result = render_images(geometry, request, grid)
        expected = np.zeros((6, 5), dtype=np.uint8)
        expected[4, 2] = 255  # Full coordinates are (4, 5); active origin is (2, 1).
        np.testing.assert_array_equal(image_array(result.images[1]), expected)
        self.assertEqual(result.metadata["focus_overlay_png"]["value"]["focus_grid_time_s"], 0)
        self.assertEqual(result.metadata["focus_overlay_png"]["value"]["origin_full_px"], [2, 1])
        self.assertEqual(result.images[1].content_id, "focus_overlay")

        neutral = expected.copy()
        neutral[4, 2] = neutral[4, 1] = neutral[4, 3] = neutral[3, 2] = neutral[5, 2] = 176
        for quality, value, visibility in (
            ("unvalidated", 1, {"state": "pass", "basis": "conservative_proof"}),
            ("unvalidated", 3, {"state": "pass", "basis": "conservative_proof"}),
            ("bench_verified", 1, {"state": "indeterminate", "reason": {"code": "bound_unavailable"}}),
        ):
            with self.subTest(quality=quality, diameter=value, visibility=visibility["state"]):
                sample = grid["samples"][0]
                sample["defocus_diameter_px"].update(validation=quality, value=value)
                sample["visibility"] = visibility
                result = render_images(geometry, request, grid)
                np.testing.assert_array_equal(image_array(result.images[1]), neutral)

    def test_circle_assumptions_are_reported_on_dependent_images(self):
        request = fixture_request()
        request["render"].update(focus_overlay=True, native_crop={"origin_px": [3, 4], "size_px": [2, 2]})
        request["coverage"]["require_image_circle"] = True
        for record in request["provenance"]:
            record["kind"] = "measured"
        request["provenance"].append(dict(request["provenance"][0], path="/image_circle", kind="assumed"))
        grid = {"time_s": 0, "samples": [{
            "pixel_active": {"state": "available", "value": [4, 4]},
            "defocus_diameter_px": {"state": "unavailable"},
            "visibility": {"state": "fail", "basis": "conservative_proof"},
        }]}
        geometry = BlurAndCircleGeometry(request)
        result = render_images(geometry, request, grid)
        validate_render_metadata(result)
        for metadata in result.metadata.values():
            self.assertEqual(metadata["assumption_paths"], ["/image_circle"])
            self.assertTrue({"/image_circle", "/camera", "/optics", "/target"} <= set(metadata["provenance_paths"]))
        request["coverage"]["require_image_circle"] = False
        result = render_images(geometry, request, grid)
        self.assertEqual(result.metadata["focus_overlay_png"]["assumption_paths"], [])
        self.assertEqual(result.metadata["active_frame_png"]["assumption_paths"], ["/image_circle"])

    def test_invalid_pixels_are_dark_and_unsupported_model_is_unavailable(self):
        request = fixture_request(duration=1, pattern="landmark_grid")
        request["exposure"]["velocity_target_mm_per_s"] = [20, 0]
        result = render_images(FixtureGeometry(request), request)
        self.assertEqual(image_array(result.images[0])[0, 0], 0)

        geometry = FixtureGeometry(request)
        with patch.object(geometry, "sensor_to_target", return_value=Unavailable("bound_unavailable", "No inverse proof.")):
            result = render_images(geometry, request)
        self.assertEqual(result.images, ())
        self.assertEqual(result.metadata["active_frame_png"]["reason"]["code"], "bound_unavailable")

    def test_data_only_bypasses_geometry_and_image_decode(self):
        request = {
            "render": {"mode": "data_only"},
            "target": {"appearance": {"kind": "image", "media_type": "image/png", "data_base64": "bad!"}},
        }
        with patch("camera_simulator_mcp.rendering.decode_monochrome") as decode:
            result = render_images(None, request)
        decode.assert_not_called()
        self.assertEqual(result.images, ())
        self.assertEqual(result.metadata["active_frame_png"]["reason"]["code"], "not_applicable")

    def test_pixel_and_sample_limits_are_enforced_before_costly_work(self):
        request = fixture_request(duration=1)
        request["target"]["appearance"] = appearance(b"bad")
        geometry = FixtureGeometry(request)
        geometry._summary = replace(
            geometry.summary,
            sensor=replace(geometry.summary.sensor, active_crop=Crop((0, 0), (4097, 1024))),
        )
        with patch("camera_simulator_mcp.rendering.decode_monochrome") as decode:
            result = render_images(geometry, request)
        decode.assert_not_called()
        self.assertEqual(result.metadata["active_frame_png"]["reason"]["code"], "limit_reached")

        request = fixture_request(duration=1)
        request["render"]["max_motion_samples"] = 33
        with self.assertRaises(RenderInputError) as raised:
            render_images(FixtureGeometry(request), request)
        self.assertEqual(raised.exception.path, "/render/max_motion_samples")

        request["render"]["max_motion_samples"] = 32
        geometry = FixtureGeometry(request)
        with patch("camera_simulator_mcp.rendering.MAX_PIXEL_TIMES", 90):
            with patch.object(geometry, "sensor_to_target", wraps=geometry.sensor_to_target) as inverse:
                result = render_images(geometry, request)
        self.assertEqual(result.metadata["active_frame_png"]["value"]["motion_sample_count"], 3)
        self.assertEqual(inverse.call_count, 90)

    def test_bad_crop_is_rejected_by_field(self):
        request = fixture_request()
        request["render"]["native_crop"] = {"origin_px": [4, 5], "size_px": [2, 1]}
        with self.assertRaises(RenderInputError) as raised:
            render_images(FixtureGeometry(request), request)
        self.assertEqual(raised.exception.path, "/render/native_crop")
        self.assertEqual(raised.exception.code, "out_of_bounds")

    def test_repeat_and_interleaved_renders_have_identical_bytes(self):
        request_a = fixture_request(pattern="landmark_grid")
        request_b = fixture_request(duration=1)
        inputs = (request_a, request_b, deepcopy(request_a), deepcopy(request_b))
        with ThreadPoolExecutor(max_workers=4) as pool:
            rendered = list(pool.map(lambda request: render_images(FixtureGeometry(request), request), inputs))
        self.assertEqual(rendered[0], rendered[2])
        self.assertEqual(rendered[1], rendered[3])
        self.assertNotEqual(rendered[0].images[0].png, rendered[1].images[0].png)


class ImageInputTests(unittest.TestCase):
    def test_invalid_and_mislabeled_images_are_rejected_by_field(self):
        png = encode_image(np.zeros((8, 8), dtype=np.uint8))
        jpeg = encode_image(np.zeros((8, 8), dtype=np.uint8), "JPEG")
        invalid_inputs = (
            dict(appearance(b""), data_base64="bad!"),
            appearance(b"not an image"),
            appearance(png[:35]),
            appearance(jpeg[:-6], "image/jpeg"),
            appearance(png, "image/jpeg"),
        )
        for invalid in invalid_inputs:
            with self.subTest(invalid=invalid["data_base64"][:16]):
                with self.assertRaises(RenderInputError) as raised:
                    decode_monochrome(invalid)
                self.assertEqual(raised.exception.code, "invalid_image")
        with self.assertRaises(RenderInputError) as raised:
            decode_monochrome(invalid_inputs[-1])
        self.assertEqual(raised.exception.path, "/target/appearance/media_type")

    def test_png_requires_a_complete_terminal_iend_chunk_with_valid_crc(self):
        png = encode_image(np.full((8, 8), 255, dtype=np.uint8))
        for malformed in (png[:-12], png[:-4], png[:-1] + bytes([png[-1] ^ 1]), png + b"trailing"):
            with self.subTest(byte_count=len(malformed)):
                with self.assertRaises(RenderInputError) as raised:
                    decode_monochrome(appearance(malformed))
                self.assertEqual(raised.exception.code, "invalid_image")
                self.assertEqual(raised.exception.path, "/target/appearance/data_base64")

    def test_jpeg_uses_encoded_orientation_and_16_bit_png_scales_grayscale(self):
        texture = np.tile(np.array([0, 0, 0, 0, 255, 255, 255, 255], dtype=np.uint8), (4, 1))
        exif = Image.Exif()
        exif[274] = 6
        decoded = decode_monochrome(appearance(encode_image(texture, "JPEG", exif=exif), "image/jpeg"))
        self.assertEqual(decoded.shape, (4, 8))
        self.assertTrue(np.all(decoded[:, :4] < 8))
        self.assertTrue(np.all(decoded[:, 4:] > 247))
        pixels = np.array([[0, 32768, 65535]], dtype=np.uint16)
        np.testing.assert_array_equal(decode_monochrome(appearance(encode_image(pixels))), [[0, 128, 255]])

    def test_dimension_limit_precedes_decode_and_preserves_structured_response(self):
        for width, height in ((8193, 1), (8192, 2049)):
            with self.subTest(width=width, height=height):
                # Valid header advertises oversized dimensions without allocating the raster.
                header = b"IHDR" + struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
                png = (
                    b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + header
                    + struct.pack(">I", zlib.crc32(header)) + b"\x00\x00\x00\x00IDAT"
                )
                request = fixture_request()
                request["target"]["appearance"] = appearance(png)
                with patch.object(Image.Image, "load", side_effect=AssertionError("raster decoded")):
                    result = render_images(FixtureGeometry(request), request)
                self.assertEqual(result.metadata["active_frame_png"]["reason"]["code"], "limit_reached")
                self.assertEqual(result.images, ())

    def test_encoded_size_limit_precedes_container_parse(self):
        with patch("camera_simulator_mcp.image_input.MAX_IMAGE_BYTES", 5):
            with self.assertRaises(ImageLimitReached):
                decode_monochrome(appearance(b"123456"))
