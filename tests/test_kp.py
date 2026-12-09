"""Exercise authentic KP records and the editor's projection of their calibration metadata."""

import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from tunersbay.definitions import load_definitions
from tunersbay.formats import kp

ROOT = Path(__file__).resolve().parents[1]


class FullKpTest(unittest.TestCase):
    def test_teaching_pack_has_same_cells_axes_and_scales_as_independent_a2l(self):
        image = bytearray(4096)
        struct.pack_into("<H", image, 0x82, 900)
        struct.pack_into("<H", image, 0x50, 1000)
        struct.pack_into("<H", image, 0x66, 40)
        a = load_definitions(ROOT / "examples/workshop.a2l", image)
        k = load_definitions(
            ROOT / "examples/workshop.kp",
            image,
            0x800000,
            default_dtype="i32",
            default_endian="big",
        )
        self.assertEqual(k.warnings, [])
        self.assertEqual(len(k.maps), 3)
        for actual, expected in zip(k.maps, a.maps, strict=True):
            with self.subTest(actual.name):
                d = actual.to_dict()
                e = expected.to_dict()
                d.pop("description")
                e.pop("description")
                self.assertEqual(d, e)
        m = k.maps[0]
        self.assertEqual(
            (m.value(image, 0, 0), m.x.value(image, 0), m.y.value(image, 0)),
            (90, 40, 1000),
        )

    def test_signed_big_endian_inverse_and_scaling_from_serialized_pack(self):
        value = {
            "description": "Pressure",
            "units": "kPa",
            "precision": 1,
            "conversion": {"factor": 0.5, "offset": -3},
        }
        point = {
            "source": "image",
            "stored": "absolute",
            "data": {"bits": 8, "signed": True},
            "address": "0x2",
            "value": {
                "description": "Temp",
                "units": "C",
                "precision": 1,
                "conversion": {"factor": 0.25, "offset": 10},
            },
        }
        row = {
            "id": "p",
            "description": "Teaching pressure",
            "shape": "2d",
            "inverse": True,
            "address": "0x8",
            "rows": 2,
            "cols": 3,
            "categories": [0],
            "data": {"bits": 16, "signed": True, "endian": "big"},
            "value": value,
            "x": point,
            "y": {"source": "ordinal", "value": value},
        }
        model = {
            "schema": "xdfkit-model/1",
            "categories": [{"id": 0, "name": "My maps"}],
            "project": {"name": "Fixture", "version": "Classroom"},
            "objects": [row],
        }
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "scaled.kp"
            source = Path(temp) / "scaled.json"
            source.write_text(json.dumps(model), encoding="utf-8")
            subprocess.run(
                [str(kp.executable()), "-f", "kp", str(source), str(path)], check=True
            )
            image = bytearray(32)
            image[2:5] = bytes([248, 0, 20])
            struct.pack_into(">h", image, 8 + (2 * 2 + 1) * 2, -50)
            result = load_definitions(path, image)
        self.assertEqual(result.warnings, [])
        m = result.maps[0]
        self.assertEqual(
            (m.dtype, m.endian, m.unit, m.column_major, m.value(image, 1, 2)),
            ("i16", "big", "kPa", True, -28),
        )
        self.assertEqual(
            (m.x.unit, m.x.value(image, 0), m.x.value(image, 2)), ("C", 8, 15)
        )

    def test_cumulative_axes_keep_breakpoints_and_warn(self):
        row = {
            "source": "image",
            "address": "0x0",
            "data": {"bits": 8},
            "value": {"units": "deg", "conversion": {"factor": 2, "offset": -1}},
        }
        for storage, expected in [
            ("add", (3, 9, 17)),
            ("subtract", (493, 497, 503)),
            ("backwards", (7, 5, 3)),
        ]:
            with self.subTest(storage):
                notices = set()
                axis = kp._axis(dict(row, stored=storage), 3, bytes([2, 3, 4]), notices)
                self.assertEqual(axis.values, expected)
                self.assertTrue(notices)
