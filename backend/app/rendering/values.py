"""Values in a design: $F/$P/$V tokens, {= … } formulas (AST-checked arithmetic only), number and date
patterns, and sample records for a preview without data.

Part of the report engine; import from backend.app.rendering.engine (see its docstring)."""
from __future__ import annotations

import ast
import operator
import re
from datetime import date, datetime
from typing import Any

from backend.app.expressions import jexpr
from backend.app.rendering.design_spec import (
    TOKEN_RE,
)

# ----------------------------------------------------------------- expressions
_BIN_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
            ast.Div: operator.truediv, ast.Mod: operator.mod}


def _to_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(",", ""))
    except ValueError:
        return None


def template_parts(text: str, formatted: bool = False) -> list[tuple[str, str]]:
    """A text field's text with {= … } formulas inside it -> [("text", …), ("formula", …), …].

    "Dear $F{Name}, you owe {=$F{Fee} * 1.17} by $P{Due}": the $F/$P/$V are filled in as they are, and each
    {= … } is a Java-style expression (like after a leading "=") whose value is put in its place. Braces and quotes
    inside the formula are allowed ({=$F{A} + "}"}). In formatted (HTML) text the formula is read without its tags
    and entities (&gt; is >). A "{=" that is never closed stays plain text."""
    parts: list[tuple[str, str]] = []
    start = 0
    while True:
        open_at = text.find("{=", start)
        if open_at < 0:
            break
        depth, quote, k = 0, "", open_at + 2
        while k < len(text):
            char = text[k]
            if quote:
                if char == "\\":
                    k += 2
                    continue
                if char == quote:
                    quote = ""
            elif char in "\"'":
                quote = char
            elif char == "{":
                depth += 1
            elif char == "}":
                if depth == 0:
                    break
                depth -= 1
            k += 1
        if k >= len(text):
            break
        formula = text[open_at + 2:k]
        if formatted:
            import html as _html  # noqa: PLC0415
            formula = _html.unescape(re.sub(r"<[^>]*>", "", formula))
        parts.append(("text", text[start:open_at]))
        parts.append(("formula", formula.strip()))
        start = k + 1
    parts.append(("text", text[start:]))
    return [part for part in parts if part[1] or part[0] == "formula"]


def fill_template(text: str, resolve, pattern: str, formatted: bool) -> str:
    """The text with each $F/$P/$V and {= … } replaced by its value. In formatted text (markup HTML / styled) the
    values are escaped, so data from the database is printed as text and can never add tags to the document."""
    import html as _html  # noqa: PLC0415

    def shown(value: Any) -> str:
        out = format_value(value, pattern)
        return _html.escape(out, quote=False) if formatted else out

    def token(match: re.Match) -> str:
        name = _html.unescape(match.group(2)) if formatted else match.group(2)
        return shown(resolve(match.group(1), name))

    out = []
    for kind, part in template_parts(text, formatted):
        out.append(shown(eval_expression(part, resolve)) if kind == "formula" else TOKEN_RE.sub(token, part))
    return "".join(out)


def eval_expression(expression: str, resolve) -> Any:
    """Java-subset expression (see jexpr.py). Any failure -> None (cell stays blank)."""
    try:
        return jexpr.evaluate(expression, resolve)
    except jexpr.JExprError:
        return None


def eval_arithmetic(expression: str, resolve) -> float | None:
    """Evaluate +,-,*,/,% over numbers/tokens. Anything else is rejected."""
    values: list[float | None] = []

    def substitute(match: re.Match) -> str:
        values.append(_to_number(resolve(match.group(1), match.group(2))))
        return f"_v{len(values) - 1}"

    source = TOKEN_RE.sub(substitute, expression)
    try:
        tree = ast.parse(source.strip(), mode="eval")
    except SyntaxError:
        return None

    def walk(node: ast.AST) -> float | None:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name) and re.fullmatch(r"_v\d+", node.id):
            return values[int(node.id[2:])]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            inner = walk(node.operand)
            return None if inner is None else (-inner if isinstance(node.op, ast.USub) else inner)
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            left, right = walk(node.left), walk(node.right)
            if left is None or right is None:
                return None
            try:
                return _BIN_OPS[type(node.op)](left, right)
            except ZeroDivisionError:
                return None
        raise ValueError("An expression may contain only numbers, tokens and + - * / %")

    try:
        return walk(tree)
    except ValueError:
        return None


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, str) and re.match(r"^\d{4}-\d{2}-\d{2}", value):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _string_width(text: str, font: str, size: float) -> float:
    from reportlab.pdfbase.pdfmetrics import stringWidth
    return stringWidth(text, font, size)


def is_date_pattern(pattern: str) -> bool:
    """SimpleDateFormat (dd/MM/yyyy, MMM-yy, HH:mm) rather than DecimalFormat (#,##0.00, 0.00E0)."""
    bare = re.sub(r"'[^']*'", "", pattern or "")
    return bool(re.search(r"[yMdHhmsEakS]", bare)) and not re.search(r"[#0]", bare)


def format_value(value: Any, pattern: str) -> str:
    if value is None:
        return ""
    if pattern:
        try:
            if is_date_pattern(pattern):
                if isinstance(value, (datetime, date)) or _parse_datetime(value) is not None:
                    return jexpr.DateFormatter(pattern).format(value)
            elif re.search(r"[#0]", pattern) and not isinstance(value, bool) and _to_number(value) is not None:
                return jexpr.DecimalFormatter(pattern).format(value)
        except (jexpr.JExprError, ArithmeticError, ValueError, TypeError):
            # e.g. a date in milliseconds outside datetime's range: fall back to the plain text below
            pass
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:g}" if abs(value) < 1e15 else str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


# ----------------------------------------------------------------- sample data
def sample_rows(columns: list[str], count: int = 24) -> list[dict[str, Any]]:
    rows = []
    for index in range(count):
        row: dict[str, Any] = {}
        for column in columns:
            lowered = column.lower()
            if re.search(r"date|time", lowered):
                row[column] = f"2026-{(index % 12) + 1:02d}-{(index % 27) + 1:02d}T09:30:00+00:00"
            elif re.search(r"amount|total|count|number|size|rate|no_of|qty|price|balance", lowered):
                row[column] = round(1000 + (index * 7919) % 90000 + index / 7, 2)
            else:
                row[column] = f"{column}-{index // 8 + 1}" if index % 2 == 0 else f"{column}-{index % 3 + 1}"
        rows.append(row)
    rows.sort(key=lambda r: tuple(str(v) for v in r.values()))
    return rows
