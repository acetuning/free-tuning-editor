"""Binary-backed definitions. File offsets and strides are expressed in bytes."""

from __future__ import annotations

import math
import operator
import struct
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation, localcontext

FORMATS = {
    "u8": "B",
    "i8": "b",
    "u16": "H",
    "i16": "h",
    "u32": "I",
    "i32": "i",
    "u64": "Q",
    "i64": "q",
    "f32": "f",
    "f64": "d",
}
CODECS = {
    (dtype, endian): struct.Struct(prefix + fmt)
    for dtype, fmt in FORMATS.items()
    for endian, prefix in (("big", ">"), ("little", "<"))
}


def _integer(value, name):
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")
    try:
        return operator.index(value)
    except TypeError as exc:
        raise ValueError(f"{name} must be an integer") from exc


def _check_encoding(dtype, endian, factor, bias, reciprocal, reciprocal_shift):
    if (dtype, endian) not in CODECS:
        raise ValueError(f"Unknown encoding {dtype} / {endian}")
    if not math.isfinite(factor) or not math.isfinite(bias) or factor == 0:
        raise ValueError("Scaling requires a finite nonzero factor and a finite offset")
    if type(reciprocal) is not bool or not math.isfinite(reciprocal_shift):
        raise ValueError("Reciprocal mode and its raw offset must be valid")


def _physical(raw, factor, bias, reciprocal, reciprocal_shift):
    if reciprocal:
        denominator = raw + reciprocal_shift
        return factor / denominator + bias if denominator else math.nan
    return raw if factor == 1 and bias == 0 else raw * factor + bias


def parse_decimal(value):
    """Parse one physical quantity; a decimal comma is valid in a scalar field."""
    text = str(value).strip()
    if text.count(",") == 1 and "." not in text:
        text = text.replace(",", ".")
    try:
        result = Decimal(text)
    except (ValueError, InvalidOperation) as exc:
        raise ValueError(f"Invalid numerical value {value!r}") from exc
    if not result.is_finite():
        raise ValueError("Enter a finite numerical value")
    return result


def display_value(value):
    if isinstance(value, int):
        return str(value)
    if math.isnan(value):
        return "undefined"
    return format(value, ".10g")


@dataclass(frozen=True)
class Axis:
    name: str = ""
    unit: str = ""
    offset: int | None = None
    dtype: str = "u16"
    endian: str = "little"
    factor: float = 1.0
    bias: float = 0.0
    values: tuple = ()
    stride: int = 0
    reciprocal: bool = False
    reciprocal_shift: float = 0.0
    scale_index: bool = False

    def __post_init__(self):
        if not isinstance(self.values, tuple):
            object.__setattr__(self, "values", tuple(self.values))

    @property
    def label(self):
        return " ".join(
            part for part in (self.name, f"[{self.unit}]" if self.unit else "") if part
        )

    def validate(self, count, size):
        _check_encoding(
            self.dtype,
            self.endian,
            self.factor,
            self.bias,
            self.reciprocal,
            self.reciprocal_shift,
        )
        if type(self.scale_index) is not bool:
            raise ValueError("Axis index scaling must be a boolean")
        width = CODECS[self.dtype, self.endian].size
        stride = _integer(self.stride, "Axis stride") or width
        if stride < width:
            raise ValueError("Axis stride is smaller than its value width")
        if self.values:
            if len(self.values) != count:
                raise ValueError(
                    f"Axis has {len(self.values)} breakpoints but needs {count}"
                )
            if any(
                not isinstance(v, (int, float)) or not math.isfinite(v)
                for v in self.values
            ):
                raise ValueError("Fixed breakpoints must be finite numbers")
            if self.offset is not None:
                raise ValueError("Choose either fixed or file-backed breakpoints")
        if self.offset is not None:
            start = _integer(self.offset, "Axis offset")
            if start < 0 or start + (count - 1) * stride + width > size:
                raise ValueError(f"Axis at {start:#x} extends outside the image")

    def value(self, data, index):
        if self.values:
            return self.values[index]
        if self.offset is None:
            return self.physical(index) if self.scale_index else index
        codec = CODECS[self.dtype, self.endian]
        start = self.offset + index * (self.stride or codec.size)
        return self.physical(codec.unpack_from(data, start)[0])

    def physical(self, raw):
        return _physical(
            raw, self.factor, self.bias, self.reciprocal, self.reciprocal_shift
        )


@dataclass(frozen=True)
class MapDef:
    name: str
    offset: int
    rows: int = 1
    cols: int = 1
    dtype: str = "u16"
    endian: str = "little"
    factor: float = 1.0
    bias: float = 0.0
    unit: str = ""
    x: Axis = field(default_factory=Axis)
    y: Axis = field(default_factory=Axis)
    row_stride: int = 0
    column_major: bool = False
    description: str = ""
    reciprocal: bool = False
    reciprocal_shift: float = 0.0

    @property
    def width(self):
        return CODECS[self.dtype, self.endian].size

    @property
    def stride(self):
        return (
            self.row_stride
            or (self.rows if self.column_major else self.cols) * self.width
        )

    def cell_offset(self, row, col):
        if not 0 <= row < self.rows or not 0 <= col < self.cols:
            raise IndexError("Cell outside the map")
        major, minor = (col, row) if self.column_major else (row, col)
        return self.offset + major * self.stride + minor * self.width

    @property
    def end(self):
        """Exclusive upper bound of the final cell in the image."""
        return self.cell_offset(self.rows - 1, self.cols - 1) + self.width

    def validate(self, image_size: int):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Give the map a name")
        _check_encoding(
            self.dtype,
            self.endian,
            self.factor,
            self.bias,
            self.reciprocal,
            self.reciprocal_shift,
        )
        if min(_integer(self.rows, "Rows"), _integer(self.cols, "Columns")) < 1:
            raise ValueError("Rows and columns must be positive")
        if not isinstance(self.column_major, bool):
            raise ValueError("Storage order must be a boolean")
        if _integer(self.offset, "Map offset") < 0 or self.offset >= image_size:
            raise ValueError("Map offset is outside the image")
        packed = (self.rows if self.column_major else self.cols) * self.width
        if (
            _integer(self.row_stride, "Storage stride") != 0
            and self.row_stride < packed
        ):
            raise ValueError(f"Storage stride must be zero or at least {packed} bytes")
        if self.end > image_size:
            raise ValueError(
                f"Map ends at 0x{self.end:X}, beyond the image end 0x{image_size:X}"
            )
        self.x.validate(self.cols, image_size)
        self.y.validate(self.rows, image_size)

    def raw(self, data, row, col):
        return CODECS[self.dtype, self.endian].unpack_from(
            data, self.cell_offset(row, col)
        )[0]

    def value(self, data, row, col):
        return self.physical(self.raw(data, row, col))

    def physical(self, raw):
        return _physical(
            raw, self.factor, self.bias, self.reciprocal, self.reciprocal_shift
        )

    def encode(self, physical):
        with localcontext() as ctx:
            ctx.prec = 48
            shifted = parse_decimal(physical) - parse_decimal(self.bias)
            if self.reciprocal:
                if not shifted:
                    raise ValueError(
                        "The reciprocal output offset has no finite raw equivalent"
                    )
                raw = parse_decimal(self.factor) / shifted - parse_decimal(
                    self.reciprocal_shift
                )
            else:
                raw = shifted / parse_decimal(self.factor)
            if self.dtype.startswith("f"):
                value = float(raw)
                if not math.isfinite(value):
                    raise ValueError(f"Value outside {self.dtype} range")
            else:
                value = int(raw.to_integral_value())
            try:
                codec = CODECS[self.dtype, self.endian]
                packed = codec.pack(value)
                if (
                    self.reciprocal
                    and codec.unpack(packed)[0] + self.reciprocal_shift == 0
                ):
                    raise ValueError(
                        "The nearest stored value is at the reciprocal pole"
                    )
                return packed
            except (OverflowError, struct.error) as exc:
                raise ValueError(f"Value outside {self.dtype} range") from exc

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        data = dict(data)
        for key in ("x", "y"):
            data[key] = Axis(**data.get(key, {}))
        return cls(**data)
