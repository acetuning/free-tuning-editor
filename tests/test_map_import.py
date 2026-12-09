import os
import random
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from tunersbay import changes, map_import
from tunersbay.document import Document, save_project
from tunersbay.maps import MapDef


def named_ols_fixture():
    def field(name):
        return struct.pack("<I", len(name)) + name.encode()

    def cstring(name):
        return field(name) + (b"\x00" if name else b"")

    original = bytearray(random.Random(66).randbytes(1024))
    original[0x120:0x124] = bytes([50, 37, 89, 63])
    modified = bytearray(original)
    modified[0x120] = 55
    header = bytearray(field("WinOLS File").ljust(24, b"\x00"))
    struct.pack_into("<I", header, 0x10, 200)
    header += field("Synthetic") + b"\xfe\xff\xff\xff"
    header += field("Example.ols") + field("1 (Original, Lesson)") + field("400")
    header = header.ljust(0x180, b"\xee")
    # One schema-200 curve, with the original 32-bit sizes and two axis records.
    record = (
        cstring("Synthetic map")
        + struct.pack("<6I", 3, 0, 1, 0, 2, 0)
        + cstring("DemoCurve")
    )
    record += bytes(4 + 1 + 4 + 48 + 4) + struct.pack("<5I", 4, 0, 4, 0, 0)
    record += (
        cstring("") + cstring("a.u.") + struct.pack("<ddII", 1.0, 0.0, 0x120, 0x124)
    )
    record += bytes(24 + 2 * 63) + b"\x01\x01\x01"
    header.extend(record)
    result = header + original + modified
    struct.pack_into("<I", result, 0x14, len(result))
    return result, bytes(original), bytes(modified)


class MapImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "donor.tbproj"
        img = bytearray(range(128))
        img[4:8] = bytes((50, 30, 25, 55))
        img[70:74] = bytes((18, 19, 20, 21))
        self.source = Document(img)
        self.maps = [
            MapDef("Load", 4, 1, 4, dtype="u8"),
            MapDef("Slope", 70, 1, 4, dtype="u8"),
        ]
        self.source.write(4, bytes([55, 33]))
        self.source.write(72, bytes([22]))
        target = bytearray(145)
        target[92:96] = bytes((80, 60, 3, 4))
        target[15:19] = img[70:74]
        self.target = Document(target)
        self.target_maps = [
            MapDef("Load", 92, 1, 4, dtype="u8"),
            MapDef("Different name", 15, 1, 4, dtype="u8"),
        ]
        save_project(self.path, self.source, [m.to_dict() for m in self.maps])

    def test_independent_offsets_original_match_and_modes(self):
        pairs, targets = map_import.match_maps(
            self.source, self.maps, self.target, self.target_maps
        )
        self.assertEqual(
            [(r.destination, r.reason) for r in pairs],
            [(0, "Name and shape"), (1, "Matching original cells")],
        )
        for mode, expected in (("absolute", 55), ("delta", 85), ("percent", 88)):
            writes, zeros = map_import.transfer_plan(
                pairs, targets, self.target.data, mode
            )
            self.assertEqual(dict(writes)[92], bytes((expected,)))
            self.assertEqual(dict(writes)[17], bytes((22,)))
            self.assertEqual(zeros, 0)
        pairs[0].selected = False
        writes, _ = map_import.transfer_plan(
            pairs, targets, self.target.data, "absolute"
        )
        self.assertEqual(writes, [(17, b"\x16")])
        self.target.apply_writes(writes)
        self.assertTrue(self.target.undo())
        self.assertEqual(self.target.data, self.target.original)

    def test_unique_payload_vs_repeated_and_manually_selected_target(self):
        pairs, targets = map_import.match_maps(self.source, self.maps, self.target, [])
        self.assertIsNone(pairs[0].destination)
        self.assertEqual(
            (pairs[1].reason, targets[pairs[1].destination].offset),
            ("Unique original bytes in image", 15),
        )
        duplicate = bytearray(self.target.original)
        duplicate[55:59] = duplicate[15:19]
        pairs, _ = map_import.match_maps(
            self.source, self.maps, Document(duplicate), []
        )
        self.assertIsNone(pairs[1].destination)

        renamed = MapDef("Manual", 92, 1, 4, dtype="u8")
        pairs, targets = map_import.match_maps(
            self.source, self.maps, self.target, [renamed, self.target_maps[1]]
        )
        dialog = map_import.MapImportDialog(
            None, pairs, targets, self.target.data, "Demo"
        )
        dialog.table.selectRow(0)
        dialog.assign(dialog.target_choice.findData(0))
        self.assertEqual(
            (pairs[0].destination, pairs[0].reason), (0, "Manual selection")
        )
        self.assertTrue(dialog.apply.isEnabled())
        self.assertIn("80 → 55", dialog.details.toPlainText())

    def test_dialog_apply_selected_and_cancel_untouched(self):
        initial = bytes(self.target.data)

        def choose_second(dialog):
            dialog.select(False)
            dialog.pairs[1].selected = True
            dialog.update_preview()
            return True

        with patch.object(
            map_import.QFileDialog, "getOpenFileName", return_value=(str(self.path), "")
        ):
            with patch.object(map_import.MapImportDialog, "exec", return_value=False):
                self.assertFalse(
                    map_import.import_map_changes(None, self.target, self.target_maps)
                )
                self.assertFalse(self.target.dirty)
                self.assertEqual(bytes(self.target.data), initial)
            with patch.object(map_import.MapImportDialog, "exec", choose_second):
                self.assertTrue(
                    map_import.import_map_changes(None, self.target, self.target_maps)
                )
                self.assertEqual(self.target.data[17], 22)
                self.assertEqual(self.target.data[92:96], initial[92:96])
        self.target.undo()
        self.assertEqual(bytes(self.target.data), initial)

    def test_named_ols_version_and_map_reader_together(self):
        contents, original, modified = named_ols_fixture()
        path = self.path.with_suffix(".ols")
        path.write_bytes(contents)
        with (
            patch.object(map_import, "_version", return_value=1),
            patch.object(map_import.QDialog, "exec", return_value=True),
        ):
            donor, maps, notes = map_import.read_donor(None, path)
        self.assertEqual((donor.original, donor.data), (original, modified))
        self.assertEqual(
            [(m.name, m.offset, m.cols, m.dtype) for m in maps],
            [("DemoCurve", 0x120, 4, "u8")],
            notes,
        )
        target = Document(original)
        pairs, targets = map_import.match_maps(donor, maps, target, [])
        writes, _ = map_import.transfer_plan(pairs, targets, target.data, "absolute")
        target.apply_writes(writes)
        self.assertEqual(target.data, modified)

    def test_empty_records_explained(self):
        with self.assertRaisesRegex(ValueError, "no addressed data records"):
            changes.flatten_records([])


if __name__ == "__main__":
    unittest.main()
