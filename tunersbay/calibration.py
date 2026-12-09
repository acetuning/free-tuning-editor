"""Derive round-trippable calibration coefficients from formulas and reference pairs."""

import ast
import math
import re
from dataclasses import dataclass
from fractions import Fraction

from .maps import parse_decimal


def _number(value):
    decimal = parse_decimal(value)
    if decimal and abs(decimal.adjusted()) > 400:
        raise ValueError("Coefficient exceeds the numerical range")
    return Fraction(decimal)


@dataclass(frozen=True)
class Calibration:
    factor: float = 1.0
    bias: float = 0.0
    reciprocal: bool = False
    shift: float = 0.0

    def __post_init__(self):
        if not self.factor or not all(
            math.isfinite(v) for v in (self.factor, self.bias, self.shift)
        ):
            raise ValueError(
                "A calibration needs a finite, nonzero scale and finite offsets"
            )

    def forward(self, raw):
        if not self.reciprocal:
            return self.factor * raw + self.bias
        if raw + self.shift == 0:
            raise ValueError("Undefined at the raw denominator zero")
        return self.factor / (raw + self.shift) + self.bias

    def backward(self, physical):
        if not self.reciprocal:
            return (physical - self.bias) / self.factor
        if physical == self.bias:
            raise ValueError("This displayed value has no finite raw equivalent")
        return self.factor / (physical - self.bias) - self.shift

    def formula(self):
        if self.reciprocal:
            return f"{self.factor:.12g} / (raw {self.shift:+.12g}) {self.bias:+.12g}"
        return f"{self.factor:.12g} × raw {self.bias:+.12g}"


def _convert(a, b, c, d, swap=False):
    """Normalize (a*x + b)/(c*x + d); matrix inversion exchanges input and output."""
    if a * d == b * c:
        raise ValueError("A constant or undefined formula has no inverse")
    if swap:
        a, b, c, d = d, -b, -c, a
    try:
        if c:
            return Calibration(
                float((b * c - a * d) / (c * c)), float(a / c), True, float(d / c)
            )
        return Calibration(float(a / d), float(b / d))
    except OverflowError as error:
        raise ValueError("Conversion exceeds the numerical range") from error


def formula_calibration(values, reciprocal=False, swap=False):
    a, b, c, d = map(_number, values)
    if reciprocal:
        # a / (b*x+c) + d
        return _convert(d * b, a + d * c, b, c, swap)
    # ((x+a)*b+c)/d
    return _convert(b, a * b + c, 0, d, swap)


def from_points(points, reciprocal=False):
    if len(points) != (3 if reciprocal else 2):
        raise ValueError(
            "Enter three reference pairs for a reciprocal curve or two for a line"
        )
    if any(not str(value).strip() for pair in points for value in pair):
        raise ValueError(
            "Fill in both the raw and displayed values for each reference point"
        )
    pairs = [tuple(map(_number, p)) for p in points]
    if len({x for x, y in pairs}) != len(pairs) or len({y for x, y in pairs}) != len(
        pairs
    ):
        raise ValueError("Reference pairs need distinct raw and displayed values")
    (x1, y1), (x2, y2) = pairs[:2]
    slope = (y2 - y1) / (x2 - x1)
    if not reciprocal:
        return _convert(slope, y1 - slope * x1, 0, 1)
    x3, y3 = pairs[2]
    next_slope = (y3 - y2) / (x3 - x2)
    if next_slope == slope:
        raise ValueError("These three points lie on a straight line")
    shift = (next_slope * x3 - slope * x1) / (slope - next_slope)
    factor = -slope * (x1 + shift) * (x2 + shift)
    if x1 + shift == 0 or not factor:
        raise ValueError("The reference points do not define a finite reciprocal curve")
    bias = y1 - factor / (x1 + shift)
    return _convert(bias, factor + bias * shift, 1, shift)


def _trim(p):
    while len(p) > 1 and p[-1] == 0:
        p.pop()
    return p


def _multiply(p, q):
    out = [0] * (len(p) + len(q) - 1)
    for i, a in enumerate(p):
        for j, b in enumerate(q):
            out[i + j] += a * b
    return _trim(out)


def expression_calibration(expression, parameters=(), swap=False):
    """Parse arithmetic as rational polynomials; only invertible supported curves survive."""
    text = expression.strip().replace("×", "*").replace("÷", "/").replace("−", "-")
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    if not text or len(text) > 350:
        raise ValueError("Enter a short arithmetic expression in x and P1–P4")
    try:
        tree = ast.parse(text, mode="eval")
    except (SyntaxError, ValueError) as error:
        raise ValueError("Invalid arithmetic expression") from error

    def parse(node):
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            return [_number(ast.get_source_segment(text, node))], [1]
        if isinstance(node, ast.Name):
            name = node.id.lower()
            if name in ("input", "x", "raw"):
                return [0, 1], [1]
            if name in ("p1", "p2", "p3", "p4") and int(name[1]) <= len(parameters):
                return [_number(parameters[int(name[1]) - 1])], [1]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            p, q = parse(node.operand)
            return ([-a for a in p] if isinstance(node.op, ast.USub) else p), q
        if isinstance(node, ast.BinOp):
            p, q = parse(node.left)
            r, s = parse(node.right)
            if isinstance(node.op, ast.Mult):
                return _multiply(p, r), _multiply(q, s)
            if isinstance(node.op, ast.Div):
                if r == [0]:
                    raise ValueError("The expression divides by zero")
                return _multiply(p, s), _multiply(q, r)
            if isinstance(node.op, (ast.Add, ast.Sub)):
                left, right = _multiply(p, s), _multiply(q, r)
                left.extend([0] * (len(right) - len(left)))
                sign = -1 if isinstance(node.op, ast.Sub) else 1
                for i, v in enumerate(right):
                    left[i] += sign * v
                return _trim(left), _multiply(q, s)
        raise ValueError("Use numbers, x, P1–P4, parentheses and +, −, × or ÷")

    numerator, denominator = parse(tree.body)
    if max(len(numerator), len(denominator)) > 2:
        raise ValueError(
            "This expression cannot be stored as a linear or shifted reciprocal calibration"
        )
    b, a = (numerator + [0])[:2]
    d, c = (denominator + [0])[:2]
    return _convert(Fraction(a), Fraction(b), Fraction(c), Fraction(d), swap)
