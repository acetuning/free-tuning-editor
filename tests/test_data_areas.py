import random
import struct
import tempfile
import unittest
from pathlib import Path

from tunersbay.detection import DataArea, detect_data_areas, detect_maps


class DataAreaDetection(unittest.TestCase):
    def test_explicit_ols_properties_require_correct_layout_count_and_image(self):
        image = b"\xe7" * 4096

        def field(text):
            return struct.pack("<I", len(text)) + text.encode()

        def project(ranges, trailer_size=len(image)):
            header = bytearray(field("WinOLS File").ljust(24, b"\x00"))
            header += field("Synthetic") + b"\xfe\xff\xff\xff"
            header += field("Lesson.ols") + field("0 (Original)") + field("1000")
            # A range-shaped description outside the properties block is unrelated.
            header += field("1: 000000-000010") + field("Example description")
            header += field(ranges) + field("0 ()") + field("X") + field("") + field("")
            header += struct.pack("<II", trailer_size, 4)
            struct.pack_into("<I", header, 0x14, len(header) + len(image))
            return header + image

        with tempfile.TemporaryDirectory() as path:
            path = Path(path) / "Lesson.ols"
            path.write_bytes(project("2: 000FFF-000FFF, 000100-0001FF"))
            self.assertEqual(detect_data_areas(image, project_path=path), [
                DataArea(0x100, 0x200, "ols"), DataArea(0xFFF, 0x1000, "ols"),
            ])
            self.assertEqual(detect_data_areas(bytes(4096), project_path=path), [])
            for ranges, size in (("2: 000111-000222", 4096), ("1: 000100-001000", 4096),
                                 ("1: 000FFF-000002", 4096), ("1: 000100-000111", 512)):
                with self.subTest(ranges=ranges, size=size):
                    path.write_bytes(project(ranges, size))
                    self.assertEqual(detect_data_areas(image, project_path=path), [])

    def test_regions_are_ordered_by_offset_and_include_the_last_full_block(self):
        size = 0x1000
        erased = b"\xff" * size
        smooth = struct.pack("<2048H", *((i % 64) * 100 for i in range(2048)))
        # A hole four blocks wide belongs to the first region. Five separates regions.
        image = erased * 2 + smooth * 16 + erased * 4 + smooth * 16 + erased * 5 + smooth * 40
        self.assertEqual(
            detect_data_areas(image + smooth[:32]),
            [DataArea(2 * size, 38 * size), DataArea(43 * size, 83 * size)],
        )

    def test_an_area_can_contain_no_map_candidates(self):
        # Ordinary smooth data without any axis headers or varying table values.
        image = b"\x31\x41" * 0x10000
        self.assertEqual(detect_maps(image), [])
        self.assertEqual(detect_data_areas(image), [DataArea(0, len(image))])

    def test_erased_random_and_small_images(self):
        for image in (b"", b"\x31\x41" * 0xffff, b"\xff" * 0x24000,
                      random.Random(12).randbytes(0x24000)):
            with self.subTest(length=len(image)):
                self.assertEqual(detect_data_areas(image), [])
