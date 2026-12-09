import random
import struct
import unittest

from tunersbay.detection import detect_maps
from tunersbay.sample import workshop


def words(*values):
    return struct.pack(f">{len(values)}H", *(v & 0xFFFF for v in values))


def counted_surface():
    x = (1000, 1300, 1700, 2000, 2400, 2850)
    y = (30, 60, 120, 180, 230)
    values = [c * 90 - r * 25 for c in range(len(x)) for r in range(len(y))]
    return words(len(x), len(y), *x, *y, *values)


class AutomaticDiscovery(unittest.TestCase):
    def test_big_endian_records_surface_and_curve(self):
        prefix = bytes([0xA7]) * 32
        curve = words(6, 100, 300, 450, 600, 750, 900, -20, -40, -60, -70, -80, -100)
        surface = counted_surface()
        image = prefix + surface + curve
        candidates = sorted(detect_maps(image), key=lambda h: h.definition.offset)
        self.assertEqual(len(candidates), 2)
        first, second = candidates
        m = first.definition
        self.assertEqual((m.offset, m.rows, m.cols, m.endian, m.dtype), (58, 5, 6, "big", "i16"))
        self.assertEqual((m.x.offset, m.y.offset, m.x.dtype, m.y.dtype), (36, 48, "u16", "u16"))
        self.assertTrue(m.column_major)
        self.assertEqual(m.value(image, 3, 0), -75)
        self.assertEqual((first.group, first.layout), ("Maps 5×6", "Word-counted axes"))
        self.assertIn("0x3A", first.reason)
        c = second.definition
        self.assertEqual((c.offset, c.x.offset, c.y.offset, second.group), (132, 120, None, "Curves 1×6"))
        self.assertEqual(c.value(image, 0, 5), -100)
        self.assertEqual(detect_maps(image, 31, 57), [])
        self.assertEqual(detect_maps(image, 31, 118)[0].definition.offset, 58)

    def test_repeated_short_byte_axes_need_record_boundaries(self):
        prefix = b"\xe7" * 40
        header = bytes([2, 20, 90])
        one = header + bytes([60, 65])
        two = header + bytes([80, 95])
        three = header + bytes([113, 120])
        self.assertEqual(detect_maps(prefix + one + two), [])
        self.assertEqual(detect_maps(prefix + one * 40), [])
        image = prefix + one + two + three
        records = sorted(detect_maps(image), key=lambda h: h.definition.offset)
        self.assertEqual([r.definition.offset for r in records], [43, 48, 53])
        self.assertTrue(all(r.layout == "Repeated counted axes" and r.group == "Curves 1×2" for r in records))
        self.assertEqual(detect_maps(image, len(prefix) + 1), [])

    def test_established_counted_layout_preserves_separate_generic_table(self):
        doc, _ = workshop()
        record = counted_surface()
        prefix = record * 5 + bytes([0xE7]) * 128
        image = prefix + doc.original
        candidates = detect_maps(image)
        expected = [n * len(record) + 26 for n in range(5)] + [len(prefix) + 0x82]
        self.assertEqual(sorted(c.definition.offset for c in candidates), expected)

    def test_random_erased_and_truncated_inputs(self):
        self.assertEqual(detect_maps(bytes([0xFF]) * 4096), [])
        self.assertEqual(detect_maps(random.Random(101).randbytes(1024 * 1024)), [])
        self.assertFalse(any(c.layout == "Word-counted axes" for c in detect_maps(counted_surface()[:-1])))
