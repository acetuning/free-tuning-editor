"""Reproduce the two offline dyno illustrations from logs or known peak values."""

import csv
import math
import re
from pathlib import Path


RPM = re.compile(r"rpm|engine speed|g28", re.I)
MAF = re.compile(r"maf|mass air flow|mass airflow|g70", re.I)
PEAK_SHAPES = (
    (0.12, 0.20, 0.32, 0.48, 0.63, 0.78, 0.88, 0.95, 1.00, 0.97, 0.92),
    (0.13, 0.22, 0.35, 0.52, 0.69, 0.83, 0.91, 0.97, 1.00, 0.98, 0.95),
    (0.32, 0.56, 0.84, 1.00, 0.98, 0.94, 0.88, 0.82, 0.74, 0.65, 0.55),
    (0.36, 0.62, 0.90, 1.00, 0.99, 0.96, 0.92, 0.87, 0.79, 0.69, 0.58),
)


def chart_round(value):
    return math.floor(value + 0.5)


def log_points(rows, rpm_col, maf_col, unit="g/s"):
    """Return RPM, estimated mechanical horsepower and Nm in RPM order."""
    scale = {"g/s": 1.0, "kg/h": 1 / 3.6}[unit]
    points = []
    for row in rows:
        try:
            rpm = float(str(row[rpm_col]).strip().replace(",", "."))
            maf = float(str(row[maf_col]).strip().replace(",", ".")) * scale
        except (ValueError, IndexError, TypeError):
            continue
        if not math.isfinite(rpm) or not math.isfinite(maf) or rpm <= 0:
            continue
        hp = maf / 0.8
        nm = hp * 7121 / rpm
        if math.isfinite(hp) and math.isfinite(nm):
            points.append((rpm, chart_round(hp), chart_round(nm)))
    return sorted(points, key=lambda row: row[0])


def peak_curves(stock_hp, tuned_hp, stock_nm, tuned_nm, rpm_max=6000):
    rpm_axis = [*range(1000, rpm_max, 500), rpm_max]
    curves = []
    for peak, shape in zip((stock_hp, tuned_hp, stock_nm, tuned_nm), PEAK_SHAPES):
        curve = []
        for i in range(len(rpm_axis)):
            position = (i / (len(rpm_axis) - 1)) * (len(shape) - 1)
            low, high = math.floor(position), math.ceil(position)
            factor = shape[low] + (shape[high] - shape[low]) * (position - low)
            curve.append(chart_round(peak * factor))
        curves.append(curve)
    return list(zip(rpm_axis, *curves))


def read_log(path):
    payload = Path(path).read_bytes()
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = payload.decode("cp1252", errors="replace")
    lines = text.splitlines()
    candidates = []
    for delimiter in (",", ";", "\t"):
        for index, row in enumerate(csv.reader(lines[:150], delimiter=delimiter)):
            if len(row) < 2:
                continue
            matches = int(any(RPM.search(v) for v in row)) + int(
                any(MAF.search(v) for v in row)
            )
            names = sum(bool(re.search(r"[a-zA-Z]", v)) for v in row)
            if names:
                candidates.append(((matches, min(names, 8), -index), delimiter, index))
    if not candidates:
        raise ValueError(
            "No column headings found. Use a CSV or TSV file with a header row."
        )
    _, delimiter, index = max(candidates, key=lambda item: item[0])
    parsed = list(csv.reader(lines, delimiter=delimiter))
    return parsed[index], parsed[index + 1 :]
