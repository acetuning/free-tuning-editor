import os
import random
import struct
import unittest
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from tunersbay.detection import detect_maps
from tunersbay.map_interpolation import interpolation_value
from tunersbay.map_properties import MapPropertiesDialog
from tunersbay.map_transfer import changed_cells, transfer_changes
from tunersbay.map_ui import MapEditor
from tunersbay.maps import Axis, MapDef
from tunersbay.sample import workshop


class Maps(unittest.TestCase):
    def test_interleaved_axis_and_column_major(self):
        image = bytes.fromhex("0064 0102 0304 00c8 0506 0708")
        d = MapDef(
            "Interleaved",
            2,
            2,
            2,
            "u16",
            "big",
            row_stride=6,
            y=Axis("Y", offset=0, endian="big", stride=6),
        )
        d.validate(len(image))
        self.assertEqual(d.value(image, 1, 1), 0x0708)
        self.assertEqual(d.y.value(image, 1), 200)
        self.assertEqual(replace(d, column_major=True).value(image, 1, 0), 0x0304)
        self.assertEqual(MapDef.from_dict(d.to_dict()), d)
        with self.assertRaises(ValueError):
            replace(d, rows=3).validate(len(image))

    def test_integer_scaling_float_and_signed_endian(self):
        d = MapDef("Scaled", 0, dtype="i16", endian="big", factor=0.25, bias=2)
        self.assertEqual(d.encode(-48), b"\xff\x38")
        self.assertEqual(d.value(d.encode(-48), 0, 0), -48)
        self.assertEqual(
            MapDef("64", 0, dtype="u64").encode(str(2**64 - 1)), b"\xff" * 8
        )
        for dtype, fmt in (("f32", "f"), ("f64", "d")):
            d = MapDef("Float", 0, dtype=dtype, endian="big")
            self.assertEqual(d.encode("-3.75"), struct.pack(">" + fmt, -3.75))
        with self.assertRaises(ValueError):
            MapDef("8", 0, dtype="u8").encode("256")

    def test_interpolation_modes(self):
        half = Decimal(".5")
        a, b, c, d, centre = map(Decimal, ["10", "20", "30", "40", "7"])
        self.assertEqual(interpolation_value("Left to right", (a, b), half, half), 15)
        self.assertEqual(interpolation_value("Top to bottom", (a, c), half, half), 20)
        self.assertEqual(
            interpolation_value("Four corners", (a, b, c, d), half, half), 25
        )
        self.assertEqual(
            interpolation_value("Five points", (a, b, c, d, centre), half, half), centre
        )
        self.assertEqual(
            interpolation_value(
                "Five points", (a, b, c, d, centre), Decimal(1), Decimal(1)
            ),
            d,
        )

    def test_physical_transfers_and_zero_base(self):
        source = MapDef("Source", 0, 1, 3, dtype="u8", factor=0.5)
        target = MapDef("Target", 3, 1, 2, dtype="u8", factor=2)
        original = bytes([20, 0, 9, 10, 12])
        working = bytes([30, 8, 2, 10, 12])
        cells = changed_cells(source, original, working)
        absolute = transfer_changes(cells, target, working, "absolute")
        self.assertEqual(absolute.writes, [(3, b"\x08"), (4, b"\x02")])
        self.assertEqual(absolute.outside, 1)
        self.assertEqual(
            transfer_changes(cells, target, working, "delta").writes,
            [(3, b"\x0c"), (4, b"\x0e")],
        )
        ratio = transfer_changes(cells, target, working, "percent")
        self.assertEqual(ratio.writes, [(3, b"\x0f")])
        self.assertEqual(ratio.zero_base, 1)

    def test_workshop_noise_and_legacy_recognition(self):
        doc, maps = workshop()
        hits = detect_maps(doc.data)
        self.assertEqual(
            [(h.definition.offset, h.definition.rows, h.definition.cols) for h in hits],
            [(0x82, 11, 14)],
        )
        self.assertEqual(
            (hits[0].definition.x.offset, hits[0].definition.y.offset), (0x66, 0x50)
        )
        self.assertGreater(hits[0].score, 0.8)
        self.assertEqual(detect_maps(random.Random(101).randbytes(262144)), [])
        self.assertEqual(detect_maps(bytes(65536)), [])
        # Irregular breakpoint spacing plus an alternating grid exercises the fixed-shape path.
        words = [7, 20, 45, 58, 500, 501, 510, 600] + [
            10,
            20,
            30,
            50,
            505,
            506,
            507,
            600,
            730,
            1000,
        ]
        words.extend(
            200 + ((r + c) % 2) * 600 + r * 10 + c * c
            for r in range(10)
            for c in range(8)
        )
        data = (
            bytes([0xAB, 0xCD]) * 64
            + struct.pack("<" + "H" * len(words), *words)
            + bytes(1000)
        )
        hits = detect_maps(data)
        self.assertEqual(
            [(h.definition.offset, h.definition.rows, h.definition.cols) for h in hits],
            [(164, 10, 8)],
        )

    def test_whole_image_and_range_beyond_24_maps(self):
        doc, _ = workshop()
        block = doc.original
        image = block * 64
        hits = detect_maps(image)
        expected = [n * len(block) + 0x82 for n in range(64)]
        self.assertEqual(sorted(h.definition.offset for h in hits), expected)
        # A range beginning at an odd address retains file-relative alignment.
        first = 41 * len(block)
        hits = detect_maps(image, first + 1, first + 3 * len(block))
        self.assertEqual(sorted(h.definition.offset for h in hits), expected[41:44])
        self.assertEqual(detect_maps(image, first + 0x50, first + 0x82), [])
        self.assertEqual(detect_maps(image, len(image), len(image)), [])
        for start, end in ((-1, 4), (1, 0), (0, len(image) + 1)):
            with self.assertRaises(ValueError):
                detect_maps(image, start, end)

    def test_bosch_counted_layouts_and_negative_controls(self):
        prefix = bytes([0xCD]) * 32
        suffix = bytes([0xE5]) * 64
        columns, rows = 8, 6
        x = bytes([2, 4, 8, 16, 24, 32, 40, 52])
        y = struct.pack("<6h", -1100, -400, 300, 1000, 1700, 2400)
        values = [
            1600 + 40 * r + 25 * c * c for c in range(columns) for r in range(rows)
        ]
        image = (
            prefix
            + bytes([columns, rows])
            + x
            + y
            + struct.pack("<48H", *values)
            + suffix
        )
        hits = detect_maps(image, layout="bosch")
        self.assertEqual(len(hits), 1)
        surface = hits[0].definition
        self.assertEqual(
            (
                surface.offset,
                surface.rows,
                surface.cols,
                surface.dtype,
                surface.column_major,
            ),
            (54, 6, 8, "u16", True),
        )
        self.assertEqual(
            (surface.x.offset, surface.x.dtype, surface.y.offset, surface.y.dtype),
            (34, "u8", 42, "i16"),
        )
        self.assertEqual(surface.value(image, 5, 7), 1600 + 40 * 5 + 25 * 7 * 7)
        self.assertEqual(detect_maps(image, 0, 54, layout="bosch"), [])
        curve = (
            prefix
            + bytes([8, 0])
            + struct.pack("<8H", 400, 800, 1200, 1600, 2000, 2400, 2800, 3200)
            + struct.pack("<8H", 1000, 1120, 1260, 1420, 1600, 1800, 2020, 2260)
            + suffix
        )
        hits = detect_maps(curve, layout="bosch")
        self.assertEqual(
            [
                (
                    h.definition.offset,
                    h.definition.cols,
                    h.definition.x.dtype,
                    h.definition.dtype,
                )
                for h in hits
            ],
            [(50, 8, "u16", "u16")],
        )
        scrambled = (
            prefix + bytes([8, 6]) + bytes([3, 5, 2, 4, 9, 7, 6, 12]) * 10 + suffix
        )
        self.assertEqual(detect_maps(scrambled, layout="bosch"), [])
        self.assertEqual(detect_maps(bytes(65536), layout="bosch"), [])
        self.assertEqual(
            detect_maps(random.Random(101).randbytes(1024 * 1024), layout="bosch"), []
        )


class NativeMapWidgets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.doc, maps = workshop()
        self.d = maps[0]
        self.editor = MapEditor()
        self.editor.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.editor.resize(840, 600)
        self.editor.set_map(self.d, self.doc.data, self.doc.original)
        self.editor.editRequested.connect(self.doc.write)
        self.editor.editBatchRequested.connect(self.doc.apply_writes)
        self.doc.listeners.append(self.editor.refresh)

    def tearDown(self):
        self.doc.listeners.clear()
        self.editor.close()

    def test_table_edits_paste_and_group_undo(self):
        model = self.editor.model
        self.assertTrue(model.setData(model.index(0, 0), "91.5"))
        self.assertEqual(self.doc.data[0x82:0x84], bytes.fromhex("9303"))
        self.assertFalse(model.setData(model.index(0, 0), "invalid"))
        self.doc.undo()
        clipboard = QApplication.clipboard()
        with patch.object(clipboard, "text", return_value="92.5\t93.5\n94.5\t95.5"):
            self.editor.paste()
        self.assertEqual(self.d.value(self.doc.data, 1, 1), 95.5)
        self.doc.undo()
        self.assertEqual(bytes(self.doc.data), self.doc.original)

    def test_decimal_comma_in_cell_and_properties(self):
        model = self.editor.model
        self.assertTrue(model.setData(model.index(0, 0), "91,5"))
        self.assertEqual(self.doc.data[0x82:0x84], bytes.fromhex("9303"))
        dlg = MapPropertiesDialog(self.d, self.doc.data)
        dlg.factor.setText("0,25")
        dlg.x.bias.setText("-1,5")
        dlg.accept()
        self.assertEqual((dlg.definition.factor, dlg.definition.x.bias), (0.25, -1.5))

    def test_properties_and_preview(self):
        dlg = MapPropertiesDialog(self.d, self.doc.data)
        dlg.rows.setValue(100000)
        ok = dlg.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.assertFalse(ok.isEnabled())
        self.assertIsNone(dlg.plot.definition)
        dlg.rows.setValue(self.d.rows)
        self.assertTrue(ok.isEnabled())
        self.assertEqual(dlg.plot.definition, self.d)
        dlg.accept()
        self.assertEqual(dlg.definition, self.d)

    def test_table_curve_surface_scalar_and_large_map_render(self):
        self.editor.show()
        self.app.processEvents()
        self.assertTrue(self.editor.preview.isVisible())
        self.editor.table.setCurrentIndex(self.editor.model.index(2, 3))
        self.assertEqual(self.editor.preview.selected, (2, 3))
        for idx in (0, 1, 2):
            self.editor.tabs.setCurrentIndex(idx)
            self.app.processEvents()
            self.assertFalse(self.editor.grab().isNull())
        large = bytes([0, 8, 19, 255, 125, 34, 234, 147]) * (256 * 256 // 4)
        self.editor.set_map(MapDef("Large", 0, 256, 256, dtype="u16"), large, large)
        self.editor.surface.grab()
        rows, cols, *_ = self.editor.surface.mesh
        self.assertEqual((rows, cols), (35, 35))
        self.editor.set_map(MapDef("Scalar", 0, dtype="u16"), large, large)
        self.assertFalse(self.editor.surface.grab().isNull())
