import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile

from tunersbay.definitions import load_definitions, save_definitions
from tunersbay.maps import Axis, MapDef
from tunersbay.sample import workshop


class DefinitionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def form(self, name, content):
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_teaching_a2l_matches_image_and_manual_axes(self):
        data = workshop()[0].data
        path = Path(__file__).resolve().parents[1] / "examples" / "workshop.a2l"
        result = load_definitions(path, data)
        self.assertEqual(result.warnings, [])
        surface, curve, gain = result.maps
        self.assertEqual((surface.offset, surface.rows, surface.cols), (0x82, 11, 14))
        self.assertEqual(
            (
                surface.value(data, 0, 0),
                surface.x.value(data, 0),
                surface.y.value(data, 0),
            ),
            (90, 40, 1000),
        )
        self.assertEqual(curve.x.values, tuple(range(0, 100, 10)))
        self.assertEqual(gain.value(data, 0, 0), 5)

    def test_a2l_direct_inline_axes_effective_counts_align_and_unsupported(self):
        defs = self.form(
            "layout.a2l",
            """
ASAP2_VERSION 1 71
/begin PROJECT P "" /begin MODULE M ""
  /begin MOD_COMMON "" BYTE_ORDER MSB_FIRST /end MOD_COMMON
  /begin RECORD_LAYOUT Layout
    NO_AXIS_PTS_X 1 UBYTE
    NO_AXIS_PTS_Y 2 UBYTE
    AXIS_PTS_X 3 UWORD INDEX_INCR DIRECT
    AXIS_PTS_Y 4 SBYTE INDEX_INCR DIRECT
    FNC_VALUES 5 SWORD COLUMN_DIR DIRECT
  /end RECORD_LAYOUT
  /begin CHARACTERISTIC T "" MAP 0x8004 Layout 0 NO_COMPU_METHOD -500 500
    /begin AXIS_DESCR STD_AXIS X NO_COMPU_METHOD 6 0 65535 /end AXIS_DESCR
    /begin AXIS_DESCR STD_AXIS Y NO_COMPU_METHOD 8 -128 127 /end AXIS_DESCR
  /end CHARACTERISTIC
  /begin RECORD_LAYOUT Unsupported FNC_VALUES 1 UWORD ROW_DIR PWORD /end RECORD_LAYOUT
  /begin CHARACTERISTIC P "address pointer" VALUE 0x8000 Unsupported 0 NO_COMPU_METHOD 0 9
  /end CHARACTERISTIC /end MODULE /end PROJECT""",
        )
        data = bytearray(100)
        data[4:6] = bytes([2, 3])
        struct.pack_into(">2H3b", data, 6, 100, 400, -1, 0, 1)
        struct.pack_into(">6h", data, 14, -10, -20, -30, 40, 50, 60)
        result = load_definitions(defs, data, 0x8000)
        self.assertEqual(len(result.maps), 1)
        m = result.maps[0]
        self.assertTrue(any("PWORD" in w for w in result.warnings))
        self.assertEqual((m.offset, m.cols, m.rows, m.column_major), (14, 2, 3, True))
        self.assertEqual((m.value(data, 2, 0), m.value(data, 1, 1)), (-30, 50))
        self.assertEqual((m.x.value(data, 1), m.y.value(data, 0)), (400, -1))

    def test_native_roundtrip_and_base_is_not_applied_to_file_offsets(self):
        model = MapDef(
            "Slope",
            4,
            2,
            2,
            dtype="i16",
            endian="big",
            factor=-0.5,
            bias=10,
            x=Axis(values=(2, 4)),
            y=Axis(offset=14, dtype="u8"),
            row_stride=6,
            description="Δ",
        )
        path = self.root / "lesson.json"
        save_definitions(path, [model])
        result = load_definitions(path, bytearray(24), 0x700000)
        self.assertEqual(result.maps, [model])
        self.assertEqual(result.warnings, [])

    def test_winols_json_and_semicolon_csv_use_relative_and_cpu_addresses(self):
        rows = [dict(Name="Example", DataOrg="eHiLo", Rows="1", Columns="2", bSigned=1)]
        rows[0].update(
            {
                "Fieldvalues.StartAddr": "$2",
                "Fieldvalues.StartAddr.Cpu": "0x4002",
                "Fieldvalues.Factor": "0.5",
                "Fieldvalues.Offset": "-1",
                "AxisX.DataSrc": "eUserdef",
                "AxisX.Values": "2 4",
            }
        )
        p = self.form("map.json", json.dumps({"maps": rows}))
        result = load_definitions(p, bytes.fromhex("0000fffa00080000"), 0x4000)
        m = result.maps[0]
        self.assertEqual(
            (m.offset, m.x.values, m.value(bytes.fromhex("0000fffa00080000"), 0, 0)),
            (2, (2, 4), -4),
        )
        path = self.form(
            "map.csv",
            'Name;DataOrg;Fieldvalues.StartAddr.Cpu;Rows;Columns\n"T;1";eByte;16389;1;2\n',
        )
        m = load_definitions(path, bytes(8), 0x4000).maps[0]
        self.assertEqual((m.name, m.offset), ("T;1", 5))
        self.assertFalse(load_definitions(path, bytes(5), 0x4000).maps)

    def test_kp_modern_legacy_and_latin1(self):
        def record(name, width, height, addr, legacy):
            label = name.encode("latin1")
            payload = bytearray(520)
            if legacy:
                for pos, n in [(0x5E, height), (0x74, width), (0x8A, addr)]:
                    struct.pack_into("<I", payload, pos, n)
            else:
                payload[157] = width
                payload[161] = height
                struct.pack_into("<I", payload, 201, addr)
            return struct.pack("<I", len(label)) + label + payload

        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(
                "intern",
                record("Courbé", 4, 1, 0x8010, True)
                + record("Surface", 2, 3, 0x8020, False),
            )
        path = self.root / "workshop.kp"
        path.write_bytes(b"synthetic teaching prefix" + stream.getvalue())
        res = load_definitions(
            path, bytes(64), 0x8000, default_dtype="u8", default_endian="big"
        )
        self.assertEqual(
            [(m.name, m.rows, m.cols, m.offset) for m in res.maps],
            [("Courbé", 1, 4, 16), ("Surface", 3, 2, 32)],
        )
        self.assertTrue(res.warnings)

    def test_dampar_multiline_typed_scalar_and_curve(self):
        path = self.form(
            "training.dam",
            """/EPR, {}, {}, DAMPAR_03
/UP, {S80166}
/SGB, {ME7.5}
/ABL, 3
/DAB, 8
/PBA, $8000h
1, /SPZ, Bias, {Example, signed 16-bit}, 1
$0040, $0010
/SPW, 10, -2, 0, 100
/ABL, 0;
2, /SPZ, Curve, {Inline axis}, 2, $0020, $0020
/SPW, 10, -2, -255, 255
/SPX, 20, 1, 0, 50, 99
/FKX, 3, 0, 0
/ABL, 2;
10, /REG, Voltage, {}, 6, 0, {V}, 2, 4, 0, 100
/REP, 1, 10, 0, 0.5, 0, 0;
20, /REG, Input, {}, 6, 0, {%}, 2, 4, 0, 100
/REP, 1, 0, 0, 1, 0, 0;
99, /SRC, input, {}, $0000, 1, 20, 2, 2;
""",
        )
        img = bytearray(100)
        struct.pack_into(">h", img, 16, -100)
        img[32:36] = bytes([3, 4, 5, 6])
        struct.pack_into(">3h", img, 36, 40, 60, 80)
        res = load_definitions(path, img, 0x8000, default_endian="big")
        self.assertEqual(len(res.maps), 2, res.warnings)
        scalar, curve = res.maps
        self.assertEqual(
            (scalar.offset, scalar.dtype, scalar.unit, scalar.value(img, 0, 0)),
            (16, "i16", "V", -60),
        )
        self.assertEqual(
            (
                curve.offset,
                curve.cols,
                curve.x.name,
                curve.x.value(img, 2),
                curve.value(img, 0, 2),
            ),
            (36, 3, "input", 6, 30),
        )

    def test_xdf_baseoffset_endianness_affine_and_nonlinear_equation(self):
        template = """<XDFFORMAT version="1.60"><XDFHEADER><BASEOFFSET offset="4096" subtract="1"/>
        </XDFHEADER><XDFTABLE><title>Ramp</title><XDFAXIS id="x"><indexcount>2</indexcount>
        <LABEL index="0" value="15"/><LABEL index="1" value="25"/></XDFAXIS><XDFAXIS id="z">
        <EMBEDDEDDATA mmedaddress="0x1004" mmedelementsizebits="16" mmedtypeflags="0x03"
         mmedrowcount="1" mmedcolcount="2"/><MATH equation="EQUATION"><VAR id="X"/></MATH>
        </XDFAXIS></XDFTABLE></XDFFORMAT>"""
        image = bytes.fromhex("00000000fcff0400")
        p = self.form("ramp.xdf", template.replace("EQUATION", "(X+2)*3"))
        m = load_definitions(p, image).maps[0]
        self.assertEqual(
            (m.offset, m.dtype, m.x.values, m.value(image, 0, 0)),
            (4, "i16", (15, 25), -6),
        )
        p = self.form("bad.xdf", template.replace("EQUATION", "X*X"))
        res = load_definitions(p, image)
        self.assertFalse(res.maps)
        self.assertIn("nonlinear", res.warnings[0])


if __name__ == "__main__":
    unittest.main()
