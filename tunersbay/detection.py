"""Local candidate discovery through the native axis-pair and fixed-shape scanners."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess

from .maps import Axis, MapDef

_METHOD_NAMES = {
    "word_counts": "Word-counted axes",
    "counted_axes": "Counted axes",
    "counted_repeat": "Repeated counted axes",
    "conventional_shape": "Conventional shape",
    "axis_pair_v2": "Adjacent axes",
    "axis_pool_v2": "Shared axes",
    "axis_pool_attach_v2": "Adjacent table with shared axes",
}


@dataclass(frozen=True)
class Candidate:
    definition: MapDef
    score: float | None
    reason: str
    layout: str = ""

    @property
    def group(self):
        d = self.definition
        kind = "Curves" if min(d.rows, d.cols) == 1 else "Maps"
        return f"{kind} {d.rows}×{d.cols}"


@dataclass(frozen=True)
class DataArea:
    """A calibration data region in half-open, image-relative file offsets."""

    start: int
    end: int
    source: str = "inferred"


def engine_path() -> Path:
    return Path(__file__).resolve().with_name("bin") / (
        "tunersbay-engine.exe" if os.name == "nt" else "tunersbay-engine"
    )


def _engine_json(args, image):
    path = engine_path()
    if not path.is_file():
        raise FileNotFoundError(
            "Map engine missing. Build it with python scripts/build_engine.py"
        )
    run = subprocess.run(
        [str(path), *args],
        input=bytes(image),
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if run.returncode:
        raise RuntimeError(
            run.stderr.decode("utf-8", "replace").strip() or "Map search failed"
        )
    return json.loads(run.stdout)


def detect_data_areas(original, *, project_path=None) -> list[DataArea]:
    """Prefer verified OLS project ranges, otherwise classify the full original image."""
    args = ["data-areas"]
    if project_path is not None:
        path = Path(project_path)
        if path.suffix.lower() == ".ols" and path.is_file():
            args.append(str(path))
    result = _engine_json(args, original)
    return [DataArea(start, end, result["source"]) for start, end in result["ranges"]]


def detect_maps(image, start=0, end=None, *, layout="auto") -> list[Candidate]:
    """Find complete candidates in the half-open file interval [start, end)."""
    end = len(image) if end is None else end
    if (
        type(start) is not int
        or type(end) is not int
        or not 0 <= start <= end <= len(image)
    ):
        raise ValueError("Search range must be a half-open interval within the image")
    if layout not in ("auto", "generic", "bosch"):
        raise ValueError(f"Unknown search layout {layout!r}")
    if end == start:
        return []
    results = []
    for item in _engine_json(["detect", str(start), str(end), layout], image):
        rows, cols, width = item["rows"], item["cols"], item["word_size"]
        offset = item["end"] + 1 - rows * cols * width
        endian = {"lohi": "little", "hilo": "big"}[item["endian"]]
        dtype = (
            "f32"
            if item.get("value_format") == "float32"
            else ("i" if item.get("value_signed") else "u") + str(8 * width)
        )
        definition = MapDef(
            name=f"Map 0x{offset:X}",
            offset=offset,
            rows=rows,
            cols=cols,
            dtype=dtype,
            endian=endian,
            column_major=item.get("column_major", False),
            x=Axis(
                name="X",
                dtype=item.get("axis_x_type") or "u16",
                offset=item.get("axis_x_addr"),
                endian=endian,
            ),
            y=Axis(
                name="Y",
                dtype=item.get("axis_y_type") or "u16",
                offset=item.get("axis_y_addr"),
                endian=endian,
            ),
        )
        definition.validate(len(image))
        method = _METHOD_NAMES.get(item.get("layout_variant")) or _METHOD_NAMES.get(
            item.get("source"), item["layout"]
        )
        axes = [
            f"{label} 0x{axis.offset:X} ({axis.dtype})"
            for label, axis in (("X", definition.x), ("Y", definition.y))
            if axis.offset is not None
        ]
        detail = item.get("description") or item["layout"]
        if area := item.get("search_area"):
            detail += f" Inferred data area 0x{area[0]:X}–0x{area[1]:X}."
        pointers = ", ".join([f"Table 0x{offset:X} ({dtype}, {endian} endian)", *axes])
        results.append(
            Candidate(definition, item["score"], f"{pointers}. {detail}", method)
        )
    return sorted(
        results, key=lambda candidate: (-candidate.score, candidate.definition.offset)
    )
