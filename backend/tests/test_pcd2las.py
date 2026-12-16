"""Binary PCD fixtures and checks for the browser conversion inputs."""

import struct
import tempfile
import unittest
from pathlib import Path

import laspy
import numpy as np

from app.converters import PcdParseError, pcd_to_las


FIXTURES = {
    "xyzi": (
        "x y z intensity", "4 4 4 4", "F F F F", "1 1 1 1", "<4f",
        [(1, -2, 3.5, 2.25), (2.5, 1, 4, 71.625)],
    ),
    "xyzil": (
        "label z _ intensity x y", "4 4 2 4 4 4", "U F U F F F", "1 1 2 1 1 1", "<IfHHfff",
        [(7, 3.5, 255, 65280, 2.25, 1, -2), (1024, 4, 127, 128, 71.625, 2.5, 1)],
    ),
    "xyzilrgba": (
        "x y z intensity label rgba", "4 4 4 4 2 4", "F F F F U U", "1 1 1 1 1 1", "<4fHI",
        [(1, -2, 3.5, 2.25, 7, 0x80335271), (2.5, 1, 4, 71.625, 1024, 0x4001F2B3)],
    ),
    "xyzrgb": (
        "x y z rgb", "4 4 4 4", "F F F F", "1 1 1 1", "<3fI",
        [(1, -2, 3.5, 0x0011A3DA), (2.5, 1, 4, 0x00F21A03)],
    ),
}


def binary_pcd(fields, sizes, types, counts, record_format, records):
    header = (
        f"VERSION 0.7\nFIELDS {fields}\nSIZE {sizes}\nTYPE {types}\nCOUNT {counts}\n"
        f"WIDTH {len(records)}\nHEIGHT 1\nPOINTS {len(records)}\nDATA binary\n"
    )
    return header.encode("ascii") + b"".join(struct.pack(record_format, *record) for record in records)


class BinaryFixtureTest(unittest.TestCase):
    def test_fixtures_contain_two_full_records(self):
        # The record lengths are independent of the converter's dtype builder.
        expected_sizes = {"xyzi": 16, "xyzil": 24, "xyzilrgba": 22, "xyzrgb": 16}
        for name, fixture in FIXTURES.items():
            with self.subTest(name=name):
                header, records = binary_pcd(*fixture).rsplit(b"DATA binary\n", 1)
                self.assertIn(b"POINTS 2\n", header)
                self.assertEqual(len(records), 2 * expected_sizes[name])
        self.assertEqual(binary_pcd(*FIXTURES["xyzilrgba"])[-4:], b"\xb3\xf2\x01\x40")
        self.assertEqual(struct.unpack_from("<f", binary_pcd(*FIXTURES["xyzi"]), -4)[0], 71.625)


class PcdToLasTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.source = Path(scratch.name) / "points.pcd"
        self.output = Path(scratch.name) / "points.las"

    def convert(self, payload):
        self.source.write_bytes(payload)
        stats = pcd_to_las(self.source, self.output)
        self.assertEqual(stats["points"], 2)
        las = laspy.read(self.output)
        np.testing.assert_allclose(np.asarray(las.xyz), [[1, -2, 3.5], [2.5, 1, 4]], atol=0.001)
        return las

    def test_preserves_fractional_source_intensity_without_inventing_color(self):
        las = self.convert(binary_pcd(*FIXTURES["xyzi"]))
        self.assertIn("source_intensity", las.point_format.dimension_names)
        np.testing.assert_array_equal(las["source_intensity"], [2.25, 71.625])
        self.assertNotIn("red", las.point_format.dimension_names)
        self.assertNotIn("source_label", las.point_format.dimension_names)

    def test_unsupported_64_bit_integer_scalar_fails_before_conversion(self):
        payload = binary_pcd("x y z intensity", "4 4 4 8", "F F F U", "1 1 1 1", "<3fQ", [
            (1, -2, 3.5, 2**50),
        ])
        self.source.write_bytes(payload)
        with self.assertRaisesRegex(PcdParseError, "intensity.*64"):
            pcd_to_las(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_preserves_field_order_padding_and_labels(self):
        las = self.convert(binary_pcd(*FIXTURES["xyzil"]))
        self.assertIn("source_label", las.point_format.dimension_names)
        np.testing.assert_array_equal(las["source_label"], [7, 1024])
        np.testing.assert_array_equal(las["source_intensity"], [2.25, 71.625])

    def test_preserves_packed_rgba_and_distinct_alpha(self):
        las = self.convert(binary_pcd(*FIXTURES["xyzilrgba"]))
        self.assertIn("source_alpha", las.point_format.dimension_names)
        np.testing.assert_array_equal(las["source_label"], [7, 1024])
        np.testing.assert_array_equal(las["source_intensity"], [2.25, 71.625])
        np.testing.assert_array_equal(las.red, [13107, 257])
        np.testing.assert_array_equal(las.green, [21074, 62194])
        np.testing.assert_array_equal(las.blue, [29041, 46003])
        np.testing.assert_array_equal(las["source_alpha"], [128, 64])

    def test_preserves_legacy_pcl_packed_rgb_without_inventing_alpha(self):
        las = self.convert(binary_pcd(*FIXTURES["xyzrgb"]))
        np.testing.assert_array_equal(las.red, [4369, 62194])
        np.testing.assert_array_equal(las.green, [41891, 6682])
        np.testing.assert_array_equal(las.blue, [56026, 771])
        self.assertNotIn("source_alpha", las.point_format.dimension_names)

    def test_preserves_split_rgba_channels(self):
        payload = binary_pcd(
            "x y z i l red green blue alpha", "4 4 4 4 4 1 1 1 1",
            "F F F F U U U U U", "1 1 1 1 1 1 1 1 1", "<4fI4B",
            [(1, -2, 3.5, 2.25, 7, 51, 82, 113, 128), (2.5, 1, 4, 71.625, 1024, 1, 242, 179, 64)],
        )
        las = self.convert(payload)
        np.testing.assert_array_equal(las.red, [13107, 257])
        np.testing.assert_array_equal(las["source_alpha"], [128, 64])
        np.testing.assert_array_equal(las["source_label"], [7, 1024])

    def test_rejects_color_shape_that_cannot_encode_rgba(self):
        payload = binary_pcd(
            "x y z rgba", "4 4 4 1", "F F F U", "1 1 1 3", "<3f3B",
            [(1, -2, 3.5, 11, 22, 33), (2.5, 1, 4, 91, 81, 71)],
        )
        with self.assertRaisesRegex(PcdParseError, "rgba"):
            self.convert(payload)
        self.assertFalse(self.output.exists())

    def test_rejects_missing_coordinate_and_truncated_records(self):
        valid = binary_pcd(*FIXTURES["xyzi"])
        for payload, error in [(valid.replace(b"x y z", b"x y w"), "x/y/z"), (valid[:-1], "数据不足")]:
            with self.subTest(error=error):
                with self.assertRaisesRegex(PcdParseError, error):
                    self.convert(payload)
                self.assertFalse(self.output.exists())
