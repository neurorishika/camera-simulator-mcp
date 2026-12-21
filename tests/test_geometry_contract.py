import json
import math
from pathlib import Path
import unittest

from camera_simulator_mcp.geometry_contract import (
    BoundedExtremum,
    DomainQuery,
    Geometry,
    Interval,
    Known,
    ParameterInterval,
    Segment,
    Unavailable,
)
from tests.geometry_stub import FixtureGeometry

FIXTURE_PATH = Path(__file__).with_name("fixtures") / "telecentric_affine.json"
PARITY_TOLERANCE = 1e-12


def assert_sequence_near(test: unittest.TestCase, actual, expected):
    test.assertEqual(len(actual), len(expected))
    for value, expected_value in zip(actual, expected, strict=True):
        test.assertAlmostEqual(value, expected_value, delta=PARITY_TOLERANCE)


def assert_certifies(test: unittest.TestCase, actual, expected: float):
    test.assertIsInstance(actual, BoundedExtremum)
    test.assertLessEqual(actual.extremum_interval.minimum, expected)
    test.assertGreaterEqual(actual.extremum_interval.maximum, expected)
    # Only accept bounds tight enough to resolve this analytical fixture.
    assert_sequence_near(
        test, (actual.extremum_interval.minimum, actual.extremum_interval.maximum),
        (expected, expected),
    )


def assert_shared_geometry_contract(test: unittest.TestCase, factory):
    """Call with a factory preparing a Geometry instance from the fixture request."""
    fixture = json.loads(FIXTURE_PATH.read_text())
    geometry: Geometry = factory(fixture["request"])

    test.assertEqual(geometry.summary.sensor.full_size_px, (10, 8))
    test.assertEqual(geometry.summary.sensor.active_crop.origin_full_px, (2, 1))
    test.assertEqual(geometry.summary.sensor.active_crop.size_px, (5, 6))
    margins = geometry.summary.target_frame_margins_at_start_px
    test.assertIsInstance(margins, Known)
    assert_sequence_near(
        test, (margins.value.left_px, margins.value.right_px, margins.value.top_px,
               margins.value.bottom_px), (-1, -2, -1, -1),
    )

    for example in fixture["points"]:
        with test.subTest(point=example):
            point = geometry.evaluate_point(tuple(example["target_mm"]), example["time_s"])
            if "unavailable" in example:
                test.assertIsInstance(point.projection, Unavailable)
                test.assertEqual(point.projection.code, example["unavailable"])
                continue
            test.assertIsInstance(point.projection, Known)
            projection = point.projection.value
            assert_sequence_near(test, projection.full_px, example["full_px"])
            assert_sequence_near(test, projection.active_px, example["active_px"])
            test.assertIsInstance(projection.jacobian_px_per_mm, Known)
            assert_sequence_near(test, projection.jacobian_px_per_mm.value[0], (2, 0))
            assert_sequence_near(test, projection.jacobian_px_per_mm.value[1], (0, 2))
            test.assertIsInstance(point.active_frame_margin_px, Known)
            test.assertAlmostEqual(point.active_frame_margin_px.value, example["margin_px"])
            test.assertIsInstance(point.working_range_margin_mm, Known)
            test.assertAlmostEqual(point.working_range_margin_mm.value, example["range_margin_mm"])
            test.assertIsInstance(point.image_circle_margin_mm, Unavailable)
            test.assertIsInstance(point.defocus_diameter_px, Unavailable)

    for example in fixture["inverse"]:
        with test.subTest(inverse=example):
            mapped = geometry.sensor_to_target(tuple(example["full_px"]), example["time_s"])
            if "unavailable" in example:
                test.assertIsInstance(mapped, Unavailable)
                test.assertEqual(mapped.code, example["unavailable"])
            else:
                test.assertIsInstance(mapped, Known)
                assert_sequence_near(test, mapped.value, example["target_mm"])

    for example in fixture["domains"]:
        with test.subTest(domain=example):
            query = DomainQuery(
                Segment(tuple(example["start_target_mm"]), tuple(example["end_target_mm"])),
                Interval(*example["exposure_s"]),
                tuple(
                    ParameterInterval(interval["path"], Interval(*interval["bounds"]))
                    for interval in example.get("uncertainty", [])
                ),
                sample_budget=16,
                bound_operation_budget=16,
            )
            evaluation = geometry.evaluate_domain(query)
            test.assertLessEqual(evaluation.samples_used, query.sample_budget)
            test.assertLessEqual(evaluation.bound_operations_used, query.bound_operation_budget)
            if "unavailable" in example:
                for unsupported in (
                    evaluation.active_frame_minimum_margin_px,
                    evaluation.working_range_minimum_margin_mm,
                    evaluation.minimum_directional_scale_px_per_mm,
                    evaluation.maximum_motion_smear_px,
                ):
                    test.assertIsInstance(unsupported, Unavailable)
                    test.assertEqual(unsupported.code, example["unavailable"])
                test.assertIsInstance(evaluation.image_circle_minimum_margin_mm, Unavailable)
                test.assertIsInstance(evaluation.maximum_defocus_diameter_px, Unavailable)
                continue
            assert_certifies(test, evaluation.active_frame_minimum_margin_px, example["frame_margin_px"])
            assert_certifies(test, evaluation.minimum_directional_scale_px_per_mm,
                             example["directional_scale_px_per_mm"])
            assert_certifies(test, evaluation.working_range_minimum_margin_mm, example["range_margin_mm"])
            assert_certifies(test, evaluation.maximum_motion_smear_px, example["smear_px"])
            test.assertIsInstance(evaluation.image_circle_minimum_margin_mm, Unavailable)
            smear_witnesses = evaluation.maximum_motion_smear_px.samples
            test.assertTrue(smear_witnesses)
            for witness in smear_witnesses:
                test.assertIsNotNone(witness.other_time_s)
                test.assertGreaterEqual(witness.other_time_s, query.exposure_s.minimum)
                test.assertLessEqual(witness.other_time_s, query.exposure_s.maximum)
            if "frame_witness" in example:
                expected = example["frame_witness"]
                matches = [
                    witness for witness in evaluation.active_frame_minimum_margin_px.samples
                    if witness.target_mm == tuple(expected["target_mm"])
                    and math.isclose(witness.time_s, expected["time_s"], abs_tol=PARITY_TOLERANCE)
                ]
                test.assertTrue(matches)
                witness = matches[0]
                test.assertAlmostEqual(witness.value, expected["value"], delta=PARITY_TOLERANCE)
                test.assertIsNotNone(witness.enclosure)
                test.assertLessEqual(witness.enclosure.minimum, expected["value"])
                test.assertGreaterEqual(witness.enclosure.maximum, expected["value"])
                test.assertLess(witness.enclosure.maximum, 0)


class GeometryContractTest(unittest.TestCase):
    def test_stub_parity(self):
        assert_shared_geometry_contract(self, FixtureGeometry)

    def test_stub_repeatability(self):
        request = json.loads(FIXTURE_PATH.read_text())["request"]
        point = (.25, -.5)
        query = DomainQuery(
            Segment((0, 0), (.5, 0)), Interval(0, 1), sample_budget=16, bound_operation_budget=16,
        )
        first, second = FixtureGeometry(request), FixtureGeometry(request)
        self.assertEqual(first.summary, second.summary)
        self.assertEqual(first.evaluate_point(point, .5), second.evaluate_point(point, .5))
        self.assertEqual(first.evaluate_domain(query), second.evaluate_domain(query))

    def test_stub_respects_zero_remaining_work(self):
        request = json.loads(FIXTURE_PATH.read_text())["request"]
        geometry = FixtureGeometry(request)
        evaluation = geometry.evaluate_domain(DomainQuery(Segment((0, 0), (.5, 0)), Interval(0, 1)))
        self.assertEqual(evaluation.active_frame_minimum_margin_px.code, "limit_reached")
        self.assertEqual(evaluation.samples_used, 0)
        self.assertEqual(evaluation.bound_operations_used, 0)
