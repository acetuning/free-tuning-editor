"""Generate the public, synthetic Gallery.bin. Run from any working directory.

Each record has one or two big-endian word counts, unsigned breakpoint words,
then signed two-byte cells. For a surface the row index changes fastest.
The labels below describe mathematical shapes; no labels are stored in the BIN.
"""

import struct
from pathlib import Path


def summit(x, y):
    return 650 + 2400 * max(0, 1 - (1.7 * x) ** 2 - (1.45 * y) ** 2) ** 2


def sigmoid(x, _y):
    t = (x + 1) / 2
    return 250 + 2700 * t * t * (3 - 2 * t)


def terraces(x, y):
    return 300 + 540 * (x > -0.5) + 620 * (x > 0) + 830 * (y > 0.15)


def basin(x, y):
    return 300 + 1100 * x * x + 1350 * y * y


def pulse(x, _y):
    return 350 + 2200 * max(0, 1 - 1.8 * abs(x + 0.12))


def saddle(x, y):
    return 1500 + 780 * x * x - 1150 * y * y


# (Teaching name, number of rows, number of columns, profile in [-1, 1]^2.)
SHAPES = (
    ("Summit", 12, 15, summit),
    ("S-curve", 1, 16, sigmoid),
    ("Terraces", 10, 18, terraces),
    ("Basin", 11, 11, basin),
    ("Pulse", 1, 19, pulse),
    ("Saddle", 10, 16, saddle),
)


def generate():
    data = bytearray(b"\xff" * 0x80)
    locations = []
    for name, rows, cols, profile in SHAPES:
        counts = [cols, rows] if rows > 1 else [cols]
        xs = [1000 + 160 * col for col in range(cols)]
        ys = [400 + 60 * row for row in range(rows)] if rows > 1 else []
        header = [*counts, *xs, *ys]
        data.extend(struct.pack(f">{len(header)}H", *header))
        locations.append((name, len(data), rows, cols))
        for col in range(cols):
            x = 2 * col / (cols - 1) - 1
            for row in range(rows):
                y = 2 * row / (rows - 1) - 1 if rows > 1 else 0
                data.extend(struct.pack(">h", round(profile(x, y))))
    data.extend(b"\xff" * (4096 - len(data)))
    return bytes(data), locations


if __name__ == "__main__":
    image, layout = generate()
    output = Path(__file__).resolve().parents[1] / "examples" / "Gallery.bin"
    output.write_bytes(image)
    print(f"{output.name} · {len(image)} bytes")
    for title, offset, rows, cols in layout:
        print(f"0x{offset:04X}  {rows:2d} × {cols:<2d}  {title}")
