from pathlib import Path
import unittest
from unittest.mock import patch

from tunersbay.changes import apply_selected, differences, preview
from tunersbay.document import Document
from tunersbay.script_import import import_script, parse_script, script_image


def script(steps, requires="", mode="absolute"):
    return f"""requires_winols "5.09"
requires_hexdump
replace_mode {mode}
begin_requires
{requires}
end_requires
begin_executable
{steps}
end_executable
"""


class ScriptTests(unittest.TestCase):
    def test_group_refinement_relative_offset_wildcard_atomic_undo(self):
        ori = bytes.fromhex("00 11 22 00 01 00 11 22 00 02 00")
        search = (
            'search K eByte 0x0 12 0% "17 34"\nsearch K eByte 3 12 0% "2"\nunique K'
        )
        # First search finds shifts +1, +6; third cell after anchor selects +6.
        text = script(
            search + '\nreplace K eByte 1 best absolute "50 ? 60"', requires=search
        )
        doc = Document(ori, "Workshop.bin")
        after = script_image(parse_script(text), doc.original)
        self.assertEqual(
            bytes(after), bytes.fromhex("00 11 22 00 01 00 11 32 00 3C 00")
        )
        self.assertEqual(bytes(doc.data), ori)
        rows = preview(doc.data, differences(ori, after))
        apply_selected(doc, rows, "Apply practice script")
        self.assertEqual(doc.data, after)
        doc.undo()
        self.assertEqual(bytes(doc.data), ori)

    def test_alternatives_and_integer_percentage_and_difference(self):
        data = bytes.fromhex("000a0050")
        text = script(
            'search S eHiLo 0 0 0% "10 80"\n'
            'replace S eHiLo 0 best absolute "18 ?"\n'
            'replace S eHiLo 0 best difference2 "-2 9"\n'
            'replace S eHiLo 0 best percent "20 -25"',
            mode="absolute percent difference2",
        )
        parsed = parse_script(text)
        self.assertEqual(script_image(parsed, data), bytes.fromhex("00120050"))
        self.assertEqual(
            script_image(parsed, data, "difference2"), bytes.fromhex("00080059")
        )
        self.assertEqual(
            script_image(parsed, data, "percent"), bytes.fromhex("000c003c")
        )

    def test_overlapping_occurrences_and_32bit_little_endian(self):
        text = script('search G eByte 0 6 0% "1 1"\nreplace G eByte 0 all absolute "2"')
        self.assertEqual(
            script_image(parse_script(text), bytes([1, 1, 1, 0])), bytes([2, 2, 1, 0])
        )
        text = script(
            'search D eLoHiLoHi 0 0 0% "305419896"\nreplace D eLoHiLoHi 0 best absolute "1"'
        )
        self.assertEqual(
            script_image(parse_script(text), bytes.fromhex("78563412")),
            b"\x01\x00\x00\x00",
        )

    def test_nonzero_tolerance_best_only_when_exact_at_nominal_address(self):
        ori = bytes([0, 5, 0, 5])
        base = 'search G eByte 1 4 30% "5"'
        text = script(base + '\nreplace G eByte 1 best absolute "9"', requires=base)
        self.assertEqual(script_image(parse_script(text), ori), bytes([0, 9, 0, 5]))
        with self.assertRaisesRegex(ValueError, "Line .*approximate matching"):
            script_image(parse_script(text), bytes([0, 4, 0, 5]))
        with self.assertRaisesRegex(ValueError, "Line .*every matching offset"):
            script_image(parse_script(text.replace("best", "all")), ori)

    def test_unsupported_syntax_and_partial_failure_do_not_change_input(self):
        original = bytearray(range(6))
        for steps, needle in (
            (
                'search G eByte 0 0 0% "0"\nreplace G eByte 0 best absolute "4"\nunknown_command',
                "unsupported instruction",
            ),
            (
                'search G eByte 0 0 0% "0"\nreplace G eByte 0 best absolute "4"\nreplace G eByte 6 all absolute "2"',
                "outside",
            ),
            ("unique Missing", "undefined search group"),
            ('search G eByte 1 6 0% "10"', "no matching position"),
        ):
            with (
                self.subTest(needle=needle),
                self.assertRaisesRegex(ValueError, "Line .*" + needle),
            ):
                script_image(parse_script(script(steps)), original)
            self.assertEqual(original, bytearray(range(6)))
        with self.assertRaisesRegex(ValueError, "Line .*unmatched"):
            parse_script("end_executable")
        with self.assertRaisesRegex(ValueError, "fractional"):
            script_image(
                parse_script(
                    script(
                        'search T eByte 1 0 0% "1"\nreplace T eByte 1 best percent "1"',
                        mode="percent",
                    )
                ),
                original,
            )

    def test_path_import_previews_before_commit_and_skips_file_picker(self):
        from tunersbay.sample import workshop

        p = Path(__file__).resolve().parents[1] / "examples" / "workshop.winolsskript"
        doc, maps = workshop()
        shown = []

        class Review:
            def __init__(self, _parent, ranges, _description):
                self.ranges = ranges
                shown.append(maps[-1].value(doc.data, 0, 0))

            def selection(self):
                return self.ranges

            def exec(self):
                return True

        with (
            patch(
                "PySide6.QtWidgets.QFileDialog.getOpenFileName",
                side_effect=AssertionError,
            ),
            patch("tunersbay.change_ui.ReviewChanges", Review),
        ):
            self.assertTrue(import_script(None, doc, p))
        self.assertEqual(shown, [5.0])
        self.assertEqual(maps[-1].value(doc.data, 0, 0), 5.25)
        doc.undo()
        self.assertEqual(doc.data, doc.original)

    def test_equal_distance_best_is_reported(self):
        text = script('search G eByte 2 2 0% "7"\nreplace G eByte 2 best absolute "8"')
        with self.assertRaisesRegex(ValueError, "two equally close"):
            script_image(parse_script(text), bytes([0, 7, 0, 7, 0]))


if __name__ == "__main__":
    unittest.main()
