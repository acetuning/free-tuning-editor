"""Reproducible teaching image. Every byte is generated here."""

import struct

from .document import Document
from .maps import Axis, MapDef


def workshop():
    image = bytearray(8192)

    def words(offset, values):
        values = list(values)
        struct.pack_into(f"<{len(values)}H", image, offset, *values)

    for i in range(40):
        words(i * 2, [137 + i * 7 if i % 2 == 0 else 52000 - i * 11])
    words(0x50, [1000 + 320 * r for r in range(11)])
    words(0x66, [40 + 25 * c for c in range(14)])
    words(0x82, [900 + r * 40 + c * c * 3 for r in range(11) for c in range(14)])
    end = 0x82 + 11 * 14 * 2
    for i in range(40):
        words(end + i * 2, [137 + i * 7 if i % 2 == 0 else 52000 - i * 11])
    words(0x300, [0, 4, 9, 17, 26, 38, 52, 69, 84, 100])
    words(0x340, [500])
    maps = [
        MapDef(
            "Load response",
            0x82,
            11,
            14,
            factor=0.1,
            unit="a.u.",
            x=Axis("Load", "a.u.", offset=0x66),
            y=Axis("Speed", "rpm", offset=0x50),
            description="Synthetic surface with file-backed axes; physical value = raw × 0.1.",
        ),
        MapDef(
            "Response curve",
            0x300,
            1,
            10,
            unit="%",
            x=Axis("Input", "%", values=tuple(range(0, 100, 10))),
            description="Synthetic 1D curve with fixed breakpoints.",
        ),
        MapDef(
            "Reference gain",
            0x340,
            factor=0.01,
            unit="a.u.",
            description="One unsigned 16-bit coefficient with linear scaling.",
        ),
    ]
    return Document(bytes(image), "Workshop.bin"), maps
