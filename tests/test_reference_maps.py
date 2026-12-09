import random
import tempfile
import unittest
from pathlib import Path

from tunersbay.document import Document, save_project
from tunersbay.maps import Axis, MapDef
from tunersbay.reference_maps import ReferenceMatcher, recognize_reference_maps


class ReferenceMapsTests(unittest.TestCase):
    def setUp(self):
        rng = random.Random(255)
        self.source = bytearray(rng.randbytes(1024))
        self.target = bytearray(rng.randbytes(1100))
        self.map = MapDef(
            "Calibration",
            100,
            4,
            5,
            factor=0.25,
            bias=10,
            unit="unit",
            x=Axis("Load", "%", 280, "i16", "big", 0.5),
            y=Axis("Speed", "rpm", 714, "u16", "little", 2),
        )
        self.target[511:551] = self.source[100:140]
        self.target[750:760] = self.source[280:290]
        self.target[25:33] = self.source[714:722]

    def test_project_uses_original_and_each_component_moves_independently(self):
        doc = Document(self.source)
        doc.write(100, b"\x00\x00")
        before = bytes(self.target)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reference.tbproj"
            save_project(path, doc, [self.map.to_dict()])
            result = recognize_reference_maps(path, before)
        self.assertEqual(result.warnings, [])
        (found,) = result.maps
        self.assertEqual((found.offset, found.x.offset, found.y.offset), (511, 750, 25))
        self.assertEqual(found.value(before, 3, 4), self.map.value(self.source, 3, 4))
        self.assertEqual(found.x.value(before, 4), self.map.x.value(self.source, 4))
        self.assertEqual(found.y.value(before, 2), self.map.y.value(self.source, 2))
        self.assertEqual(bytes(self.target), before)

    def test_repeated_axis_and_missing_table_are_reported(self):
        self.target[850:860] = self.source[280:290]
        with self.assertRaisesRegex(ValueError, "X: multiple matches in destination"):
            ReferenceMatcher(bytes(self.source), bytes(self.target)).relocate(self.map)
        self.target[530] ^= 0xFF
        with self.assertRaisesRegex(ValueError, "TABLE: no complete match"):
            ReferenceMatcher(bytes(self.source), bytes(self.target)).relocate(self.map)

    def test_context_disambiguates_only_when_intervening_bytes_still_match(self):
        m = MapDef("Table", 100, 2, 4, x=Axis(offset=88), y=Axis(values=(2, 10)))
        self.target[300:328] = self.source[88:116]
        self.target[412:420] = self.source[88:96]
        self.target[636:652] = self.source[100:116]
        relocated = ReferenceMatcher(bytes(self.source), bytes(self.target)).relocate(m)
        self.assertEqual(
            (relocated.offset, relocated.x.offset, relocated.y), (312, 300, m.y)
        )
        self.target[309] ^= 1
        with self.assertRaisesRegex(ValueError, "multiple matches"):
            ReferenceMatcher(bytes(self.source), bytes(self.target)).relocate(m)

    def test_row_padding_axis_stride_and_column_major(self):
        m = MapDef(
            "Padded",
            230,
            3,
            4,
            dtype="u16",
            endian="big",
            column_major=True,
            row_stride=10,
            x=Axis(offset=50, dtype="u16", stride=6),
        )
        for i in range(4):
            self.target[450 + i * 10 : 456 + i * 10] = self.source[
                230 + i * 10 : 236 + i * 10
            ]
            self.target[800 + i * 6 : 802 + i * 6] = self.source[
                50 + i * 6 : 52 + i * 6
            ]
        relocated = ReferenceMatcher(bytes(self.source), bytes(self.target)).relocate(m)
        self.assertEqual(
            (
                relocated.offset,
                relocated.x.offset,
                relocated.row_stride,
                relocated.y.offset,
            ),
            (450, 800, 10, None),
        )
        self.assertEqual(relocated.value(self.target, 2, 3), m.value(self.source, 2, 3))

    def test_duplicate_reference_and_identical_image(self):
        self.source[900:940] = self.source[100:140]
        with self.assertRaisesRegex(ValueError, "multiple matches in reference"):
            ReferenceMatcher(bytes(self.source), bytes(self.target)).relocate(self.map)
        self.assertEqual(
            ReferenceMatcher(bytes(self.source), bytes(self.source)).relocate(self.map),
            self.map,
        )

    def test_full_table_required_on_scalar_and_one_dimensional_curve(self):
        m = MapDef("Curve", 44, 1, 16, dtype="u8", x=Axis(values=tuple(range(16))))
        self.target[444:460] = self.source[44:60]
        found = ReferenceMatcher(bytes(self.source), bytes(self.target)).relocate(m)
        self.assertEqual((found.offset, found.x), (444, m.x))
        self.target[459] ^= 0xFF
        with self.assertRaisesRegex(ValueError, "no complete match"):
            ReferenceMatcher(bytes(self.source), bytes(self.target)).relocate(m)


if __name__ == "__main__":
    unittest.main()
