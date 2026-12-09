import os
import random
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog
from tunersbay import change_ui, changes, dyno, dyno_ui
from tunersbay.document import Document, Edit, export_binary, load_project, save_project


def ihex(address, kind, payload):
    head = (
        bytes((len(payload),)) + address.to_bytes(2, "big") + bytes((kind,)) + payload
    )
    return ":" + (head + bytes((-sum(head) & 255,))).hex().upper()


def srec(address, kind, payload):
    width = {"1": 2, "2": 3, "3": 4, "7": 4}[kind]
    head = bytes((len(payload) + width + 1,)) + address.to_bytes(width, "big") + payload
    return "S" + kind + (head + bytes((~sum(head) & 255,))).hex().upper()


def synthetic_ols(images):
    def field(text):
        return struct.pack("<I", len(text)) + text.encode()

    header = bytearray(field("WinOLS File").ljust(24, b"\x00"))
    header += field("Synthetic") + b"\xfe\xff\xff\xff"
    header += (
        field("Example.ols")
        + field("1 (Original, Lesson)")
        + field(f"{len(images[0]):X}")
    )
    result = header + b"".join(images)
    struct.pack_into("<I", result, 0x14, len(result))
    return result


class DocumentAndImport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_atomic_history_savepoint_and_project(self):
        doc = Document(b"ABCDEFGH", "Example.bin", 0x800000)
        changes_seen = []
        doc.listeners.append(lambda: changes_seen.append(bytes(doc.data)))
        self.assertRaises(ValueError, doc.apply_writes, [(1, b"x"), (8, b"y")])
        self.assertEqual(bytes(doc.data), doc.original)
        self.assertFalse(doc.dirty)
        self.assertTrue(doc.apply_writes([(2, b"cd"), (1, b"b")]))
        history = []
        self.assertTrue(doc.apply_metadata((), ("Demo",), history.append, "Add map"))
        proj = self.root / "example.tbproj"
        save_project(proj, doc, [{"name": "Demo"}])
        self.assertFalse(doc.dirty)
        self.assertTrue(doc.undo())
        self.assertEqual(history, [("Demo",), ()])
        self.assertTrue(doc.dirty)
        self.assertTrue(doc.redo())
        self.assertFalse(doc.dirty)
        doc.undo()
        doc.write(0, b"a")
        self.assertTrue(doc.dirty)
        self.assertFalse(doc.can_redo)
        self.assertEqual(len(changes_seen), 6)
        loaded, maps = load_project(proj)
        self.assertEqual(maps, [{"name": "Demo"}])
        self.assertEqual(
            (loaded.original, loaded.data, loaded.base_address),
            (b"ABCDEFGH", b"AbcdEFGH", 0x800000),
        )
        export_binary(self.root / "copy.bin", loaded)
        self.assertEqual((self.root / "copy.bin").read_bytes(), b"AbcdEFGH")

    def test_shift_range_precision_partial_and_conflicts(self):
        ori = random.Random(42).randbytes(980)
        mod = bytearray(ori)
        mod[200:206] = bytes(x ^ 0xFF for x in mod[200:206])
        doc = Document(b"prefix" + ori + b"suffix")
        shift, score = changes.reference_shift(doc.original, ori)
        self.assertEqual((shift, score), (6, 100))
        doc.write(208, bytes([ori[202] ^ 0x7F]))
        doc.write(210, mod[204:205])
        ranges = changes.preview(doc.data, changes.differences(ori, mod), shift)
        self.assertEqual(
            [r.status for r in ranges],
            ["Ready", "Conflict", "Ready", "Already present", "Ready"],
        )
        before = bytes(doc.data)
        self.assertRaises(ValueError, changes.apply_selected, doc, ranges)
        self.assertEqual(bytes(doc.data), before)
        self.assertTrue(changes.apply_selected(doc, [ranges[0], ranges[-1]]))
        self.assertEqual(doc.data[206:208], mod[200:202])
        self.assertEqual(doc.data[209], ori[203])
        doc.undo()
        self.assertEqual(bytes(doc.data), before)
        self.assertRaises(ValueError, changes.reference_shift, b"abc", b"gggggg")

    def test_differences_cross_chunk_boundary(self):
        original = b"\x99" * (65536 * 3)
        edited = bytearray(original)
        edited[65535:65537] = b"xx"
        edited[131071] = 45
        self.assertEqual(
            list(changes.differences(original, edited)),
            [Edit(65535, b"\x99\x99", b"xx"), Edit(131071, b"\x99", b"-")],
        )

    def test_patch_roundtrip_and_ips_records(self):
        doc = Document(b"\0" * 17)
        doc.write(2, b"XY")
        doc.write(8, b"ZZZZ")
        path = self.root / "sample.tbpatch"
        changes.save_patch(path, doc)
        edits = changes.read_patch(path, len(doc.data))
        target = Document(doc.original)
        changes.apply_selected(target, changes.preview(target.data, edits))
        self.assertEqual(target.data, doc.data)
        self.assertRaises(ValueError, changes.read_patch, path, 18)
        ips = b"PATCH\x00\x00\x02\x00\x02XY\x00\x00\x08\x00\x00\x00\x04ZEOF"
        self.assertEqual(changes.ips_image(ips, doc.original), doc.data)
        self.assertRaises(ValueError, changes.ips_image, ips[:-1], doc.original)
        self.assertRaises(
            ValueError, changes.ips_image, ips + b"\0\0\x01", doc.original
        )

    def test_sparse_formats_at_high_addresses_and_bad_checksums(self):
        records = [
            ihex(0, 4, b"\x80\x00"),
            ihex(0x10, 0, b"ABC"),
            ihex(0x1A, 0, b"DEF"),
            ihex(0, 1, b""),
        ]
        intel = self.root / "sample.hex"
        intel.write_text("\n".join(records))
        motorola = self.root / "sample.s37"
        motorola.write_text(
            "\n".join(
                [
                    srec(0x80000010, "3", b"ABC"),
                    srec(0x8000001A, "3", b"DEF"),
                    srec(0, "7", b""),
                ]
            )
        )
        groups = changes.address_records(intel, "ihex")
        self.assertEqual(groups, changes.address_records(motorola, "srec"))
        with_comments = ["; Calibration export", ";", *records, "\x1a"]
        intel.write_bytes(("\r\n".join(with_comments)).encode("ascii"))
        self.assertEqual(groups, changes.address_records(intel, "ihex"))
        source = change_ui.open_image(None, intel)
        self.assertEqual(source.base_address, 0x80000010)
        self.assertEqual(source.original, b"ABC" + b"\xff" * 7 + b"DEF")
        self.assertEqual(
            list(changes.addressed_edits(groups, source.base_address, b"\0" * 13)),
            [Edit(0, b"\0" * 3, b"ABC"), Edit(10, b"\0" * 3, b"DEF")],
        )
        intel.write_text("\n".join(records[:-1]))
        with self.assertRaisesRegex(ValueError, "end-of-file"):
            changes.address_records(intel, "ihex")
        intel.write_text("\n".join([records[0][:-2] + "00", *records[1:]]))
        with self.assertRaisesRegex(ValueError, "checksum"):
            changes.address_records(intel, "ihex")
        for invalid in (
            [*records, records[1]],
            [*records, "\x1a", records[1]],
            [*records[:-1], "\x1a"],
            [*records[:-1], records[-1] + " ; inline comment"],
        ):
            with self.subTest(invalid=invalid):
                intel.write_text("\n".join(invalid))
                with self.assertRaises(ValueError):
                    changes.address_records(intel, "ihex")

    def test_ols_versions_selected_change_ui_and_undo(self):
        before = random.Random(17).randbytes(0x400)
        after = bytearray(before)
        after[115:118] = bytes(value ^ 127 for value in after[115:118])
        path = self.root / "two.ols"
        path.write_bytes(synthetic_ols([before, after]))
        self.assertEqual(changes.ols_versions(path), (["Original", "Lesson"], 0))
        self.assertEqual(changes.ols_image(path, 1), after)
        with patch.object(change_ui, "_version", return_value=1):
            opened = change_ui.open_image(None, path)
        self.assertEqual(opened.original, before)
        self.assertEqual(opened.data, after)
        self.assertFalse(opened.dirty)
        saved = self.root / "version.tbpatch"
        changes.save_patch(saved, opened)
        self.assertEqual(
            changes.read_patch(saved, len(before)),
            list(changes.differences(before, after)),
        )
        self.assertTrue(opened.undo())
        self.assertEqual(opened.data, before)
        self.assertTrue(opened.redo())
        self.assertFalse(opened.dirty)
        target = Document(before)
        with (
            patch.object(change_ui, "_version", return_value=1),
            patch.object(
                change_ui.ReviewChanges,
                "exec",
                return_value=QDialog.DialogCode.Accepted,
            ),
        ):
            self.assertTrue(change_ui._load_import(None, target, "ols", path))
        self.assertEqual(target.data, after)
        self.assertTrue(target.undo())
        self.assertEqual(target.data, before)

    def test_incompatible_ols_images_offer_choice_or_standalone(self):
        labels = (["Original", "Long", "Same size"], 0)
        images = (b"abc", b"abcd", b"abC")
        with (
            patch.object(changes, "ols_versions", return_value=labels),
            patch.object(changes, "ols_image", side_effect=lambda path, i: images[i]),
        ):
            for decision, clicks, expected in (
                ("choose", [1, 2], (b"abc", b"abC")),
                ("standalone", [1], (b"abcd", b"abcd")),
                ("cancel", [1], None),
            ):
                with (
                    self.subTest(decision=decision),
                    patch.object(change_ui, "_version", side_effect=clicks),
                    patch.object(
                        change_ui, "_different_image_sizes", return_value=decision
                    ),
                ):
                    opened = change_ui.open_image(None, self.root / "versions.ols")
                    result = (
                        None
                        if opened is None
                        else (opened.original, bytes(opened.data))
                    )
                    self.assertEqual(result, expected)

    def test_native_import_entry_for_each_file_type(self):
        before = bytes(range(128))
        after = bytearray(before)
        after[5:7] = b"xy"
        doc = Document(before)
        doc.write(5, b"xy")
        ori = self.root / "ori.bin"
        mod = self.root / "mod.bin"
        proj = self.root / "saved.tbproj"
        delta = self.root / "patch.tbpatch"
        ips = self.root / "patch.ips"
        hexfile = self.root / "records.hex"
        sfile = self.root / "records.s37"
        ori.write_bytes(before)
        mod.write_bytes(after)
        save_project(proj, doc, [])
        changes.save_patch(delta, doc)
        ips.write_bytes(b"PATCH\x00\x00\x05\x00\x02xyEOF")
        hexfile.write_text("\n".join([ihex(5, 0, b"xy"), ihex(0, 1, b"")]))
        sfile.write_text(srec(5, "3", b"xy") + "\n" + srec(0, "7", b""))
        for mode, files in [
            ("modified", [mod]),
            ("pair", [ori, mod]),
            ("project", [proj]),
            ("patch", [delta]),
            ("ips", [ips]),
            ("ihex", [hexfile]),
            ("srec", [sfile]),
        ]:
            with self.subTest(mode=mode):
                target = Document(before)
                chosen_files = [(str(p), "") for p in files]
                with (
                    patch.object(
                        change_ui.QFileDialog,
                        "getOpenFileName",
                        side_effect=chosen_files,
                    ),
                    patch.object(
                        change_ui.ReviewChanges,
                        "exec",
                        return_value=QDialog.DialogCode.Accepted,
                    ),
                    patch.object(
                        change_ui.QInputDialog, "getText", return_value=("0x0", True)
                    ),
                ):
                    self.assertTrue(change_ui.run_import(None, target, mode))
                self.assertEqual(target.data, after)
                self.assertTrue(target.undo())
                self.assertEqual(target.data, before)
                self.assertTrue(target.redo())
                self.assertEqual(target.data, after)

    def test_csv_estimates_range_and_native_plot(self):
        log = self.root / "log.csv"
        log.write_text(
            "Engine speed (rpm);Mass air flow (kg/h)\n3000;432,0\n0;66\n2000;201,6\n4000;576\n"
        )
        headers, rows = dyno.read_log(log)
        self.assertEqual(len(headers), 2)
        self.assertEqual(
            dyno.log_points(rows, 0, 1, "kg/h"),
            [(2000, 70, 249), (3000, 150, 356), (4000, 200, 356)],
        )
        self.assertEqual(
            dyno.peak_curves(200, 240, 300, 360)[5], (3500, 156, 199, 282, 346)
        )
        self.assertEqual(
            [r[0] for r in dyno.peak_curves(100, 100, 100, 100, 5750)][-2:],
            [5500, 5750],
        )
        panel = dyno_ui.LogPanel()
        with patch.object(
            dyno_ui.QFileDialog, "getOpenFileName", return_value=(str(log), "")
        ):
            panel.open()
        panel.first.setValue(3)
        self.assertEqual(len(panel.plot.points), 2)
        self.assertIn("200 hp at 4000 rpm", panel.summary.text())
        self.assertTrue(panel.plot.grab().save(str(self.root / "chart.png")))
        self.assertGreater((self.root / "chart.png").stat().st_size, 500)


if __name__ == "__main__":
    unittest.main()
