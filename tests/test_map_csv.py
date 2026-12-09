import struct
import tempfile
import unittest
from pathlib import Path

from tunersbay.definitions import load_definition_files, load_definitions


EXPORT = """ECM Titanium Exported Map
PROJ: Teaching image
DRV : teaching.DRT
MAP : Example
Addr: 10
Size: 2x3
Unit: kPa
rpm|load;5,0;7,5;12,0
900;1,25;5,00;8,75
1600;2,50;11,25;13,75
"""


class MapCsv(unittest.TestCase):
    def setUp(self):
        context = tempfile.TemporaryDirectory()
        self.addCleanup(context.cleanup)
        self.root = Path(context.name)

    def file(self, name, content, encoding="utf-8"):
        path = self.root / name
        path.write_text(content, encoding=encoding)
        return path

    def test_ecm_keeps_hex_offset_axes_parts_and_fits_the_original(self):
        path = self.file("example__map2of3.CSV", EXPORT)
        original = bytes(16) + struct.pack(">6H", 5, 20, 35, 10, 45, 55)
        edited = bytearray(original)
        edited[16:18] = bytes.fromhex("010A")
        result = load_definitions(path, edited, 0x800000, original_image=original)
        self.assertEqual(result.warnings, [])
        m, = result.maps
        self.assertEqual((m.offset, m.rows, m.cols, m.unit), (16, 2, 3, "kPa"))
        self.assertEqual((m.x.name, m.x.values), ("load", (5, 7.5, 12)))
        self.assertEqual((m.y.name, m.y.values), ("rpm", (900, 1600)))
        self.assertIn("part 2 of 3", m.description)
        self.assertEqual(m.value(original, 1, 2), 13.75)
        self.assertEqual(m.value(edited, 0, 0), 66.5)
        self.assertEqual((m.dtype, m.endian, m.column_major), ("u16", "big", False))

    def test_checks_column_order_and_byte_width_at_end_of_file(self):
        path = self.file("map.CSV", EXPORT)
        image = bytes(16) + bytes([5, 10, 20, 45, 35, 55])
        m, = load_definitions(path, image).maps
        self.assertEqual((m.dtype, m.column_major, m.end), ("u8", True, len(image)))
        self.assertEqual(m.value(image, 0, 2), 8.75)
        self.assertEqual(m.value(image, 1, 0), 2.5)

    def test_unmatched_and_constant_exports_keep_raw_units(self):
        path = self.file("map.CSV", EXPORT)
        image = bytes([0] * 40)
        result = load_definitions(path, image, default_endian="big", default_dtype="i8")
        self.assertIn("unverified", result.warnings[0])
        m, = result.maps
        self.assertEqual((m.dtype, m.factor, m.bias, m.unit), ("i8", 1, 0, ""))
        self.assertIn("Exported unit kPa", m.description)
        self.assertEqual(m.x.values, (5, 7.5, 12))

    def test_older_compact_winols_translation_and_quoted_names(self):
        path = self.file("maps.csv", 'sep=;\nAdresse;Name;Größe;Kommentar\n'
                         '"$0";"Hexdump";;\n"$10";"Mühle; rechts";"3x2";"Maß"\n'
                         '28;"Kurve";"2x1";""\n', "cp1252")
        reply = load_definitions(path, bytes(32), 0x180000, default_dtype="i16", default_endian="big")
        self.assertEqual(len(reply.warnings), 1)
        self.assertEqual([(m.offset, m.rows, m.cols) for m in reply.maps], [(16, 2, 3), (28, 1, 2)])
        self.assertEqual((reply.maps[0].name, reply.maps[0].description), ("Mühle; rechts", "Maß"))
        self.assertEqual(reply.maps[0].endian, "big")

    def test_batch_diagnostics_and_extended_property_csv(self):
        compact = self.file("list.csv", "Address,Name,Size,Id\n2,Curve,3x1,curve_id\n31,Overrun,4x1,id\n")
        bad = self.file("bad.CSV", EXPORT.replace("Size: 2x3", "Size: 3x2"))
        extended = self.file("full.csv", "Name;Rows;Columns;Fieldvalues.StartAddr.Cpu;DataOrg\nS;1;2;$8004;eHiLo\n")
        loaded = load_definition_files([bad, compact, extended], bytes(32), 0x8000)
        self.assertEqual([(m.name, m.offset) for m in loaded.maps], [("Curve", 2), ("S", 4)])
        self.assertTrue(any("bad.CSV" in w and "columns" in w for w in loaded.warnings))
        self.assertTrue(any("list.csv" in w and "beyond" in w for w in loaded.warnings))
        self.assertEqual(len(load_definition_files(compact, bytes(32)).maps), 1)

    def test_refuses_missing_offset_axis_count_and_nonfinite_values(self):
        for damaged in (EXPORT.replace("Addr: 10", ""), EXPORT.replace("900;1,25", "900"),
                        EXPORT.replace("1,25", "NaN"), EXPORT.replace("Addr: 10", "Addr: 2000")):
            path = self.file("broken.csv", damaged)
            with self.assertRaises(ValueError):
                load_definitions(path, bytes(64))
        path = self.file("dyno.csv", "time,rpm,speed\n0,1000,30\n")
        with self.assertRaisesRegex(ValueError, "WinOLS.*ECM"):
            load_definitions(path, bytes(64))
