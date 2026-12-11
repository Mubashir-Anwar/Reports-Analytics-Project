"""Safe interpreter for the Java subset used in classic reports report expressions.

No eval(), no Java, no attribute access outside a fixed whitelist. Supports:
  literals, $F{} $P{} $V{} tokens, + - * / %, comparison, && || !, ternary,
  string methods (equals, trim, isEmpty, length, substring, ...),
  new DecimalFormat(p).format(n), new SimpleDateFormat(p).format(d) / .parse(s),
  new Date(), Double.parseDouble, Integer.parseInt, new Double(x), Math.*, String.valueOf.
Raises JExprError on anything unsupported or on a runtime failure (callers blank the cell).
"""
from __future__ import annotations

import math
import re
from contextvars import ContextVar
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Any, Callable

MAX_EXPRESSION_CHARS = 4000
MAX_STRING = 100_000
MAX_DEPTH = 60


class JExprError(ValueError):
    pass


# ------------------------------------------------------------------ tokenizer
_TOKEN_RE = re.compile(
    r"""\s*(?:
      (?P<ref>\$[FPV]\{[^{}]+\})
     |(?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
     |(?P<num>\d+\.\d*(?:[eE][+-]?\d+)?[dDfF]?|\.\d+[dDfF]?|\d+[lL]?)
     |(?P<name>[A-Za-z_][A-Za-z0-9_]*)
     |(?P<op>->|\|\||&&|==|!=|<=|>=|[-+*/%<>!?:(),.\[\]])
    )""",
    re.X,
)
# whitespace plus Java comments (// to end of line, /* ... */) between tokens
_SKIP_RE = re.compile(r"(?:\s+|//[^\n]*|/\*.*?\*/)*", re.S)
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "'": "'", "b": "\b", "f": "\f"}


def _unescape(raw: str) -> str:
    out, i = [], 0
    body = raw[1:-1]
    while i < len(body):
        char = body[i]
        if char == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            if nxt == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", body[i + 2:i + 6]):
                out.append(chr(int(body[i + 2:i + 6], 16)))
                i += 6
                continue
            out.append(_ESCAPES.get(nxt, nxt))
            i += 2
        else:
            out.append(char)
            i += 1
    return "".join(out)


def _tokenize(text: str) -> list[tuple[str, Any]]:
    tokens: list[tuple[str, Any]] = []
    pos = 0
    while pos < len(text):
        pos = _SKIP_RE.match(text, pos).end()
        if pos >= len(text):
            break
        match = _TOKEN_RE.match(text, pos)
        if not match or match.end() == pos:
            raise JExprError(f"Unsupported character near: {text[pos:pos + 20]!r}")
        pos = match.end()
        kind = match.lastgroup
        value = match.group(kind)
        if kind == "str":
            tokens.append(("str", _unescape(value)))
        elif kind == "num":
            if re.fullmatch(r"\d+[lL]?", value):
                tokens.append(("num", int(value.rstrip("lL"))))
            else:
                tokens.append(("num", float(value.rstrip("dDfF"))))
        else:
            tokens.append((kind, value))
    return tokens


# --------------------------------------------------------------------- parser
_STATIC_CLASSES = {"Double", "Integer", "Long", "String", "Math", "Boolean", "BigDecimal", "Float", "Short",
                   # java.time (Java 8+): parse / now / format with DateTimeFormatter.ofPattern
                   "Base64",                     # a picture kept as base64 text: Base64.decodeBase64(x) / Base64.getDecoder().decode(x)
                   "OffsetDateTime", "LocalDateTime", "LocalDate", "ZonedDateTime", "Instant", "DateTimeFormatter",
                   # lists: Arrays.asList(text.split(",")).stream().map(c -> "x" + c).collect(Collectors.joining(","))
                   "Arrays", "List", "Collections", "Collectors"}
# (java.util.Collection) value: the type in brackets changes nothing here
_CAST_CLASSES = {"Object", "String", "Integer", "Long", "Short", "Double", "Float", "Number", "BigDecimal", "Boolean", "Date",
                 "Collection", "List", "ArrayList", "Iterable", "Map"}
_TIME_CLASSES = {"OffsetDateTime", "LocalDateTime", "LocalDate", "ZonedDateTime", "Instant"}
_NEW_CLASSES = {"Date", "DecimalFormat", "SimpleDateFormat", "Double", "Integer", "Long", "String", "BigDecimal", "Float", "GregorianCalendar",
                "ByteArrayInputStream", "ArrayList"}
_PACKAGE_PREFIXES = ("java", "lang", "util", "text", "math", "sql", "io", "org", "apache", "commons", "codec", "binary")


class _Parser:
    def __init__(self, tokens: list[tuple[str, Any]], local_names: frozenset[str] = frozenset()):
        self.tokens = tokens
        self.pos = 0
        self.depth = 0
        self.local_names = local_names  # a custom function's own parameters (bare names in its body)

    def peek(self, offset: int = 0):
        index = self.pos + offset
        return self.tokens[index] if index < len(self.tokens) else (None, None)

    def take(self):
        token = self.peek()
        self.pos += 1
        return token

    def accept(self, kind: str, value: Any = None) -> bool:
        token = self.peek()
        if token[0] == kind and (value is None or token[1] == value):
            self.pos += 1
            return True
        return False

    def expect(self, kind: str, value: Any = None):
        if not self.accept(kind, value):
            raise JExprError(f"Expected {value or kind}, found {self.peek()[1]!r}")

    def parse(self):
        node = self.ternary()
        if self.pos != len(self.tokens):
            raise JExprError(f"Unexpected token: {self.peek()[1]!r}")
        return node

    def _enter(self):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise JExprError("The expression is nested too deeply")

    def ternary(self):
        self._enter()
        cond = self.or_()
        if self.accept("op", "?"):
            yes = self.ternary()
            self.expect("op", ":")
            no = self.ternary()
            self.depth -= 1
            return ("cond", cond, yes, no)
        self.depth -= 1
        return cond

    def or_(self):
        node = self.and_()
        while self.accept("op", "||"):
            node = ("or", node, self.and_())
        return node

    def and_(self):
        node = self.equality()
        while self.accept("op", "&&"):
            node = ("and", node, self.equality())
        return node

    def equality(self):
        node = self.relational()
        while self.peek()[0] == "op" and self.peek()[1] in ("==", "!="):
            op = self.take()[1]
            node = ("cmp", op, node, self.relational())
        return node

    def relational(self):
        node = self.additive()
        while self.peek()[0] == "op" and self.peek()[1] in ("<", ">", "<=", ">="):
            op = self.take()[1]
            node = ("cmp", op, node, self.additive())
        return node

    def additive(self):
        node = self.multiplicative()
        while self.peek()[0] == "op" and self.peek()[1] in ("+", "-"):
            op = self.take()[1]
            node = ("bin", op, node, self.multiplicative())
        return node

    def multiplicative(self):
        node = self.unary()
        while self.peek()[0] == "op" and self.peek()[1] in ("*", "/", "%"):
            op = self.take()[1]
            node = ("bin", op, node, self.unary())
        return node

    def unary(self):
        self._enter()
        try:
            if self.accept("op", "!"):
                return ("not", self.unary())
            if self.accept("op", "-"):
                return ("neg", self.unary())
            if self.accept("op", "+"):
                return self.unary()
            if self._cast():
                return self.unary()
            return self.postfix(self.primary())
        finally:
            self.depth -= 1

    def _cast(self) -> bool:
        """Step over a Java cast, e.g. (java.util.Collection) or (List<String>); False when the bracket is not one."""
        start = self.pos
        if self.accept("op", "(") and self.peek()[0] == "name" and self.peek()[1] not in self.local_names:
            name = self._dotted()[-1]
            self._generic()
            if name in _CAST_CLASSES and self.accept("op", ")"):
                kind, value = self.peek()
                if kind in ("ref", "str", "num", "name") or (kind, value) == ("op", "("):
                    return True
        self.pos = start
        return False

    def _generic(self) -> None:
        """Step over <> or <String>."""
        if self.accept("op", "<"):
            if self.peek()[0] == "name":
                self._dotted()
            self.expect("op", ">")

    def argument(self):
        """A value, or a lambda with one input: c -> "x" + c."""
        brackets = 1 if self.peek() == ("op", "(") and self.peek(1)[0] == "name" and self.peek(2) == ("op", ")") else 0
        kind, name = self.peek(brackets)
        if kind != "name" or self.peek(1 + 2 * brackets) != ("op", "->"):
            return self.ternary()
        if not PARAM_NAME_RE.fullmatch(name) or name in ("true", "false", "null", "new"):
            raise JExprError(f"{name} cannot be the name before ->")
        self.pos += 2 + 2 * brackets
        outer = self.local_names
        self.local_names = outer | {name}
        try:
            return ("lambda", name, self.ternary())
        finally:
            self.local_names = outer

    def args(self) -> list:
        self.expect("op", "(")
        values = []
        if not self.accept("op", ")"):
            values.append(self.argument())
            while self.accept("op", ","):
                values.append(self.argument())
            self.expect("op", ")")
        return values

    def postfix(self, node):
        while True:
            if self.accept("op", "["):                      # list[0], map["key"], "text".split(":")[1]
                node = ("index", node, self.ternary())
                self.expect("op", "]")
                continue
            if not self.accept("op", "."):
                return node
            kind, name = self.take()
            if kind != "name":
                raise JExprError("A method name is expected")
            if self.peek() != ("op", "("):
                if name == "length":                        # Java array: text.split(",").length
                    node = ("length", node)
                    continue
                raise JExprError(f"Field access .{name} is not supported")
            node = ("call", node, name, self.args())

    def primary(self):
        kind, value = self.take()
        if kind in ("num", "str"):
            return ("lit", value)
        if kind == "ref":
            return ("ref", value[1], value[3:-1].strip())
        if kind == "op" and value == "(":
            node = self.ternary()
            self.expect("op", ")")
            return node
        if kind == "name":
            if value == "true":
                return ("lit", True)
            if value == "false":
                return ("lit", False)
            if value == "null":
                return ("lit", None)
            if value == "new":
                parts = self._dotted()
                cls = parts[-1]
                if cls not in _NEW_CLASSES:
                    raise JExprError(f"new {cls} is not supported")
                self._generic()
                return ("new", cls, self.args())
            if value in self.local_names:
                return ("local", value)
            if self.peek() == ("op", "(") and CUSTOM_NAME_RE.fullmatch(value):
                return ("fn", value, self.args())  # a custom function of the report: Name(arg, ...)
            parts = [value]
            while self.peek() == ("op", ".") and self.peek(1)[0] == "name" and self.peek(2) == ("op", "."):
                self.take()
                parts.append(self.take()[1])
            if self.peek() == ("op", ".") and self.peek(1)[0] == "name" and self.peek(2) == ("op", "("):
                self.take()
                method = self.take()[1]
                cls = parts[-1]
                if cls not in _STATIC_CLASSES:
                    raise JExprError(f"{'.'.join(parts)}.{method}() is not supported")
                return ("static", cls, method, self.args())
            raise JExprError(f"Unknown name: {value}")
        if kind is None:
            raise JExprError("The formula ends too early (a value or a closing bracket is missing)")
        raise JExprError(f"Unexpected token: {value!r}")

    def _dotted(self) -> list[str]:
        parts = []
        kind, value = self.take()
        if kind != "name":
            raise JExprError("A class name is expected")
        parts.append(value)
        while self.peek() == ("op", ".") and self.peek(1)[0] == "name":
            self.take()
            parts.append(self.take()[1])
        return parts


@lru_cache(maxsize=2048)
def compile_expression(text: str):
    if len(text) > MAX_EXPRESSION_CHARS:
        raise JExprError("The expression is too long")
    return _Parser(_tokenize(text.strip())).parse()


def check_syntax(text: str) -> bool:
    try:
        compile_expression(text)
        return True
    except (JExprError, RecursionError):
        return False


# ---------------------------------------------------------- Java-ish helpers
def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def to_number(value: Any) -> int | float:
    if _is_num(value):
        return value
    if isinstance(value, str):
        try:
            text = value.strip().replace(",", "")
            return int(text) if re.fullmatch(r"[+-]?\d+", text) else float(text)
        except ValueError:
            pass
    if hasattr(value, "to_decimal"):
        return float(value.to_decimal())
    raise JExprError(f"Not a number: {value!r}")


def java_str(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        # Java's Double.toString spelling; int(inf/nan) would raise in Python.
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        if value == int(value) and abs(value) < 1e7:
            return f"{value:.1f}"
        return repr(value)
    if isinstance(value, (datetime, date)):
        return value.strftime("%a %b %d %H:%M:%S UTC %Y")
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(java_str(item) for item in value) + "]"
    return str(value)


def _cap(text: str) -> str:
    if len(text) > MAX_STRING:
        raise JExprError("The result is too large")
    return text


# --- DecimalFormat
class DecimalFormatter:
    def __init__(self, pattern: str):
        positive, _, negative = pattern.partition(";")
        # Java "#,##0.00;(#,##0.00)": the second part gives the prefix/suffix of negative numbers
        self.negative = self._split(negative)[0::2] if negative else None
        # scientific "0.00E0": mantissa pattern + minimum exponent digits
        self.exponent = 0
        science = re.fullmatch(r"([^E]*[#0.])E(0+)(.*)", positive)
        if science and "'" not in positive:
            positive, self.exponent = science.group(1) + science.group(3), len(science.group(2))
        self.prefix, self.core, self.suffix = self._split(positive)
        self.percent = "%" in (self.prefix + self.suffix)
        integer, _, fraction = self.core.partition(".")
        self.min_int = integer.replace(",", "").count("0")
        self.group = len(integer) - integer.rfind(",") - 1 if "," in integer else 0
        self.min_frac = fraction.count("0")
        self.max_frac = len(fraction)

    @staticmethod
    def _split(pattern: str) -> tuple[str, str, str]:
        out, quoted, i = ["", "", ""], False, 0
        stage = 0
        while i < len(pattern):
            char = pattern[i]
            if char == "'":
                if pattern[i + 1:i + 2] == "'":
                    out[stage] += "'"
                    i += 2
                    continue
                quoted = not quoted
                i += 1
                continue
            if not quoted and char in "#0,." and stage < 2 and not (stage == 0 and char == "." and not re.match(r"\.[#0]", pattern[i:])):
                stage = 1
                out[1] += char
            else:
                if stage == 1:
                    stage = 2
                out[stage] += char
            i += 1
        return out[0], out[1], out[2]

    def format(self, value: Any) -> str:
        number = to_number(value)
        if self.percent:
            number = number * 100
        # Java DecimalFormat prints NaN bare and infinity as the ∞ symbol inside prefix/suffix.
        if isinstance(number, float) and math.isnan(number):
            return "NaN"
        negative = number < 0
        number = abs(number)
        if isinstance(number, float) and math.isinf(number):
            return ("-" if negative else "") + self.prefix + "∞" + self.suffix
        power = None
        if self.exponent:
            power = 0 if number == 0 else math.floor(math.log10(number))
            number = number / (10 ** power) if number else 0.0
        from decimal import ROUND_HALF_EVEN, Decimal
        quantum = Decimal(1).scaleb(-self.max_frac)
        dec = Decimal(repr(float(number)) if isinstance(number, float) else number).quantize(quantum, rounding=ROUND_HALF_EVEN)
        text = f"{dec:f}"
        whole, _, frac = text.partition(".")
        frac = frac.rstrip("0")
        frac = frac.ljust(self.min_frac, "0")
        whole = whole.lstrip("0")
        whole = whole.rjust(self.min_int, "0")
        if self.group and whole:
            groups = []
            while len(whole) > self.group:
                groups.insert(0, whole[-self.group:])
                whole = whole[:-self.group]
            groups.insert(0, whole)
            whole = ",".join(groups)
        body = whole + ("." + frac if frac else "")
        if body == "":
            body = "0"
        if power is not None:
            if whole.replace(",", "") == "10":       # 9.995 rounded up to 10.00: one more power of ten
                return DecimalFormatter._rescale(self, -number if negative else number, power)
            body += "E" + ("-" if power < 0 else "") + str(abs(power)).rjust(self.exponent, "0")
        if negative and body.strip("0.,E-") not in ("", "E"):
            if self.negative is not None:
                return self.negative[0] + body + self.negative[1]
            return "-" + self.prefix + body + self.suffix
        return self.prefix + body + self.suffix

    def _rescale(self, mantissa: float, power: int) -> str:
        sign = "-" if mantissa < 0 else ""
        again = DecimalFormatter.__new__(DecimalFormatter)
        again.__dict__.update(self.__dict__)
        again.exponent = 0
        body = again.format(abs(mantissa) / 10)
        body = body[len(self.prefix):len(body) - len(self.suffix) if self.suffix else None]
        text = body + "E" + ("-" if power + 1 < 0 else "") + str(abs(power + 1)).rjust(self.exponent, "0")
        if sign and self.negative is not None:
            return self.negative[0] + text + self.negative[1]
        return sign + self.prefix + text + self.suffix


# --- SimpleDateFormat
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _date_tokens(pattern: str) -> list[tuple[str, str]]:
    tokens, i = [], 0
    while i < len(pattern):
        char = pattern[i]
        if char == "'":
            j = i + 1
            literal = ""
            while j < len(pattern):
                if pattern[j] == "'":
                    if pattern[j + 1:j + 2] == "'":
                        literal += "'"
                        j += 2
                        continue
                    break
                literal += pattern[j]
                j += 1
            tokens.append(("lit", literal or "'"))
            i = j + 1
        elif char.isalpha():
            j = i
            while j < len(pattern) and pattern[j] == char:
                j += 1
            if char not in "yMdHhmsSaEzZk":
                raise JExprError(f"The date pattern letter '{char}' is not supported")
            tokens.append((char, pattern[i:j]))
            i = j
        else:
            tokens.append(("lit", char))
            i += 1
    return tokens


class DateFormatter:
    def __init__(self, pattern: str):
        self.tokens = _date_tokens(pattern)

    def format(self, value: Any) -> str:
        moment = to_datetime(value)
        out = []
        for kind, text in self.tokens:
            n = len(text)
            if kind == "lit":
                out.append(text)
            elif kind == "y":
                out.append(f"{moment.year % 100:02d}" if n == 2 else f"{moment.year:0{max(n, 1)}d}")
            elif kind == "M":
                out.append(_MONTHS[moment.month - 1] if n >= 4 else _MONTHS[moment.month - 1][:3] if n == 3 else f"{moment.month:0{n}d}")
            elif kind == "d":
                out.append(f"{moment.day:0{n}d}")
            elif kind == "H":
                out.append(f"{moment.hour:0{n}d}")
            elif kind == "k":
                out.append(f"{(moment.hour or 24):0{n}d}")
            elif kind == "h":
                out.append(f"{(moment.hour % 12 or 12):0{n}d}")
            elif kind == "m":
                out.append(f"{moment.minute:0{n}d}")
            elif kind == "s":
                out.append(f"{moment.second:0{n}d}")
            elif kind == "S":
                out.append(f"{moment.microsecond // 1000:03d}"[:n].ljust(n, "0") if n <= 3 else f"{moment.microsecond // 1000:0{n}d}")
            elif kind == "a":
                out.append("AM" if moment.hour < 12 else "PM")
            elif kind == "E":
                name = _DAYS[moment.weekday()]
                out.append(name if n >= 4 else name[:3])
            elif kind == "z":
                out.append("UTC")
            elif kind == "Z":
                out.append("+0000")
        return "".join(out)

    def parse(self, value: Any) -> datetime:
        if not isinstance(value, str):
            raise JExprError("parse() needs text")
        regex, order = "", []
        for kind, text in self.tokens:
            n = len(text)
            if kind == "lit":
                regex += re.escape(text)
            elif kind in "yMdHhmsSkaEzZ":
                if kind == "M" and n >= 3:
                    regex += "([A-Za-z]+)"
                elif kind == "y":
                    regex += r"(\d{4})" if n != 2 else r"(\d{2})"
                elif kind in "aEzZ":
                    regex += r"([A-Za-z+\-0-9:]+)"
                elif kind == "S":
                    regex += r"(\d{1,9})"
                else:
                    regex += r"(\d{1,2})"
                order.append((kind, n))
        match = re.fullmatch(regex, value.strip())
        if not match:
            raise JExprError(f"The date could not be parsed: {value[:40]!r}")
        parts = {"y": 1970, "M": 1, "d": 1, "H": 0, "m": 0, "s": 0, "S": 0}
        pm = None
        for (kind, n), raw in zip(order, match.groups()):
            if kind == "y":
                parts["y"] = int(raw) + (2000 if n == 2 else 0)
            elif kind == "M":
                parts["M"] = (int(raw) if n < 3 else [m[:3].lower() for m in _MONTHS].index(raw[:3].lower()) + 1)
            elif kind in "dHms":
                parts[kind] = int(raw)
            elif kind == "h":
                parts["H"] = int(raw) % 12
            elif kind == "k":
                parts["H"] = int(raw) % 24
            elif kind == "S":
                parts["S"] = int(raw[:3].ljust(3, "0"))
            elif kind == "a":
                pm = raw.upper() == "PM"
        if pm:
            parts["H"] += 12
        try:
            return datetime(parts["y"], parts["M"], parts["d"], parts["H"], parts["m"], parts["s"], parts["S"] * 1000)
        except ValueError as error:
            raise JExprError(str(error)) from error


def to_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, str):
        text = value.strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}", text):
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
                return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed
            except ValueError:
                pass
    if _is_num(value):
        return datetime(1970, 1, 1) + timedelta(milliseconds=value)
    raise JExprError(f"Not a date: {value!r}")


# ------------------------------------------------------------------ evaluator
def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        raise JExprError("null condition")
    raise JExprError("A condition must be a boolean")


def _equal(left: Any, right: Any) -> bool:
    if _is_num(left) and _is_num(right):
        return left == right
    return left == right


def _arith(op: str, left: Any, right: Any) -> Any:
    if op == "+" and (isinstance(left, str) or isinstance(right, str)):
        return _cap(java_str(left) + java_str(right))
    a, b = to_number(left), to_number(right)
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if b == 0:
        raise JExprError("Division by zero")
    if op == "/":
        if isinstance(a, int) and isinstance(b, int):
            return int(a / b)
        return a / b
    return math.fmod(a, b) if isinstance(a, float) or isinstance(b, float) else int(math.fmod(a, b))


def _java_regex(pattern: Any) -> "re.Pattern[str]":
    """A Java regular expression (as in String.replaceAll) for Python; the common syntax is the same."""
    text = java_str(pattern)
    if len(text) > 500:
        raise JExprError("The regular expression is longer than 500 characters")
    try:
        return re.compile(text)
    except re.error as exc:
        raise JExprError(f"The regular expression could not be read: {exc}") from None


def _java_replacement(replacement: Any) -> Callable[["re.Match[str]"], str]:
    """Java replacement text: $1 or ${name} insert a group; a backslash makes the next character literal."""
    text = java_str(replacement)

    def build(match: "re.Match[str]") -> str:
        out, i = [], 0
        while i < len(text):
            char = text[i]
            if char == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 2
            elif char == "$" and i + 1 < len(text) and text[i + 1].isdigit():
                j = i + 1
                while j < len(text) and text[j].isdigit():
                    j += 1
                out.append(match.group(int(text[i + 1:j])) or "")
                i = j
            elif char == "$" and text[i + 1:i + 2] == "{" and "}" in text[i:]:
                end = text.index("}", i)
                out.append(match.group(text[i + 2:end]) or "")
                i = end + 1
            else:
                out.append(char)
                i += 1
        return "".join(out)
    return build


_STRING_METHODS: dict[str, Callable[..., Any]] = {
    "replaceAll": lambda s, a, b: _cap(_java_regex(a).sub(_java_replacement(b), s)),
    "replaceFirst": lambda s, a, b: _cap(_java_regex(a).sub(_java_replacement(b), s, count=1)),
    "matches": lambda s, a: _java_regex(a).fullmatch(s) is not None,
    "equals": lambda s, o: isinstance(o, str) and s == o,
    "equalsIgnoreCase": lambda s, o: isinstance(o, str) and s.lower() == o.lower(),
    "trim": lambda s: s.strip(),
    "isEmpty": lambda s: len(s) == 0,
    "length": lambda s: len(s),
    "toUpperCase": lambda s: s.upper(),
    "toLowerCase": lambda s: s.lower(),
    "contains": lambda s, o: java_str(o) in s,
    "startsWith": lambda s, o: s.startswith(java_str(o)),
    "endsWith": lambda s, o: s.endswith(java_str(o)),
    "indexOf": lambda s, o: s.find(java_str(o)),
    "lastIndexOf": lambda s, o: s.rfind(java_str(o)),
    "replace": lambda s, a, b: _cap(s.replace(java_str(a), java_str(b))),
    "concat": lambda s, o: _cap(s + java_str(o)),
    "toString": lambda s: s,
    "getBytes": lambda s, _charset=None: s,              # only used to hand text to a Base64 decoder
    "charAt": lambda s, i: s[i] if 0 <= i < len(s) else (_ for _ in ()).throw(JExprError("charAt range")),
}


def _split(s: str, pattern: Any, limit: Any = 0) -> list[str]:
    """String.split(regex[, limit]) like Java: limit 0 drops trailing empty strings."""
    limit = int(to_number(limit))
    regex = _java_regex(pattern)
    if s == "":
        return [""]                            # Java: no match -> the original string
    parts = regex.split(s, maxsplit=limit - 1 if limit > 0 else 0)
    first = regex.match(s)
    if first is not None and first.end() == 0 and parts and parts[0] == "":
        parts = parts[1:]                      # Java 8+: a zero-width match at the start adds no empty first part
    if limit == 0:
        while parts and parts[-1] == "":
            parts.pop()
    if len(parts) > 10_000:
        raise JExprError("split() produced too many parts")
    return parts


_STRING_METHODS["split"] = _split


def _index(target: Any, key: Any) -> Any:
    """Groovy subscript (classic reports with language="groovy"): list[0], map["Name"], text[0].

    Like Groovy, an index past the end gives null and a negative index counts from the end.
    """
    if target is None:
        raise JExprError("[...] used on null")
    if isinstance(target, dict):
        return target.get(key if isinstance(key, str) else java_str(key))
    if isinstance(target, (list, tuple, str)):
        if not _is_num(key) or int(key) != key:
            raise JExprError("A list index must be a whole number")
        index = int(key)
        if -len(target) <= index < len(target):
            return target[index]
        return None
    raise JExprError("[...] is only supported on lists, maps and text")


_LIST_METHODS: dict[str, Callable[..., Any]] = {
    "size": lambda items: len(items),
    "isEmpty": lambda items: len(items) == 0,
    "contains": lambda items, value: any(_equal(item, value) for item in items),
    "indexOf": lambda items, value: next((i for i, item in enumerate(items) if _equal(item, value)), -1),
}
_MAP_METHODS: dict[str, Callable[..., Any]] = {
    "get": lambda mapping, key: mapping.get(key if isinstance(key, str) else java_str(key)),
    "containsKey": lambda mapping, key: (key if isinstance(key, str) else java_str(key)) in mapping,
    "size": lambda mapping: len(mapping),
    "isEmpty": lambda mapping: len(mapping) == 0,
}


class Base64Decoder:
    """java.util.Base64 / commons-codec: text → bytes (a picture stored as base64)."""
    MAX_CHARS = 8_000_000

    def decode(self, value: Any) -> bytes:
        import base64  # noqa: PLC0415
        if isinstance(value, (bytes, bytearray)):
            value = bytes(value).decode("ascii", "ignore")
        text = re.sub(r"\s+", "", java_str(value))
        if len(text) > self.MAX_CHARS:
            raise JExprError("The base64 text is too long")
        try:
            return base64.b64decode(text + "=" * (-len(text) % 4))
        except ValueError:
            raise JExprError("Not base64 text") from None


class Calendar:
    """java.util.GregorianCalendar subset: built from fields, .getTime() gives the Date (a datetime)."""

    def __init__(self, moment: datetime):
        self.moment = moment


def _gregorian(args: list) -> Calendar:
    if not args:
        return Calendar(datetime.now(timezone.utc).replace(tzinfo=None))
    if len(args) not in (3, 5, 6):
        raise JExprError("GregorianCalendar(year, month, day[, hour, minute[, second]]) expected")
    numbers = [int(to_number(a)) for a in args] + [0] * (6 - len(args))
    year, month, day, hour, minute, second = numbers
    # Java is lenient (month 12 = next January, day 0 = last day of previous month): normalise the same way.
    year += month // 12
    month %= 12
    try:
        moment = datetime(year, month + 1, 1) + timedelta(days=day - 1, hours=hour, minutes=minute, seconds=second)
    except (ValueError, OverflowError) as error:
        raise JExprError(f"Invalid GregorianCalendar date: {error}") from None
    return Calendar(moment)


_EPOCH = datetime(1970, 1, 1)
# java.util.Date getters (deprecated in Java but common in classic reports): getYear() is year - 1900,
# getMonth() is 0-11, getDay() is 0 = Sunday.
_DATE_METHODS: dict[str, Callable[[datetime], Any]] = {
    "getYear": lambda d: d.year - 1900,
    "getMonth": lambda d: d.month - 1,
    "getDate": lambda d: d.day,
    "getDay": lambda d: (d.weekday() + 1) % 7,
    "getHours": lambda d: d.hour,
    "getMinutes": lambda d: d.minute,
    "getSeconds": lambda d: d.second,
    "getTime": lambda d: int((d - _EPOCH).total_seconds() * 1000),
}


def _java_pow(x: float, y: float) -> float:
    """Math.pow with Java results instead of Python exceptions: overflow -> ±Infinity, domain error -> NaN."""
    try:
        return math.pow(x, y)
    except OverflowError:
        odd_power_of_negative = x < 0 and float(y).is_integer() and int(y) % 2 == 1
        return -math.inf if odd_power_of_negative else math.inf
    except ValueError:
        return math.nan


def _substring(s: str, start: int, end: int | None = None) -> str:
    end = len(s) if end is None else end
    if not (isinstance(start, int) and isinstance(end, int)) or start < 0 or end > len(s) or start > end:
        raise JExprError("substring range galat")
    return s[start:end]


# ------------------------------------------------------------------ custom functions (defined in the report design)
CUSTOM_NAME_RE = re.compile(r"[A-Z][A-Za-z0-9_]{0,39}")
PARAM_NAME_RE = re.compile(r"[a-z][A-Za-z0-9_]{0,29}")
MAX_FUNCTIONS = 50
MAX_CALL_DEPTH = 8
_FUNCTIONS: ContextVar[dict[str, tuple[tuple[str, ...], Any]]] = ContextVar("report_functions", default={})


def compile_function(name: str, params: Any, body: Any) -> tuple[tuple[str, ...], Any]:
    """One custom function → (parameter names, parsed body). Raises JExprError with a plain message."""
    if not CUSTOM_NAME_RE.fullmatch(str(name or "")):
        raise JExprError(f"Function name {name!r}: start with a capital letter, then letters, digits or _ (e.g. FullName)")
    names = tuple(str(p) for p in (params or []))
    if len(names) > 8:
        raise JExprError(f"Function {name}: at most 8 inputs")
    for param in names:
        if not PARAM_NAME_RE.fullmatch(param):
            raise JExprError(f"Function {name}: input {param!r} must start with a small letter (e.g. amount)")
    if len(set(names)) != len(names):
        raise JExprError(f"Function {name}: two inputs have the same name")
    text = str(body or "").strip()
    if not text:
        raise JExprError(f"Function {name}: the formula is empty")
    if len(text) > MAX_EXPRESSION_CHARS:
        raise JExprError(f"Function {name}: the formula is too long")
    try:
        tree = _Parser(_tokenize(text), frozenset(names)).parse()
    except JExprError as error:
        raise JExprError(f"Function {name}: {error}") from None
    return names, tree


def compile_functions(items: Any) -> dict[str, tuple[tuple[str, ...], Any]]:
    """The design's "functions" list → {name: (params, tree)}; raises JExprError on the first bad one."""
    out: dict[str, tuple[tuple[str, ...], Any]] = {}
    for item in (items or [])[:MAX_FUNCTIONS]:
        if not isinstance(item, dict):
            raise JExprError("Each custom function must be an object")
        name = str(item.get("name", ""))
        if name in out:
            raise JExprError(f"The function {name} is defined twice")
        out[name] = compile_function(name, item.get("params"), item.get("body"))
    return out


def use_functions(items: Any) -> None:
    """Make a design's custom functions callable for the expressions evaluated from now on (this request/thread).
    Functions already in use stay available (a subreport adds its own); bad definitions are skipped."""
    current = dict(_FUNCTIONS.get())
    for item in (items or [])[:MAX_FUNCTIONS]:
        try:
            current[str(item.get("name"))] = compile_function(item.get("name"), item.get("params"), item.get("body"))
        except (JExprError, AttributeError):
            continue
    _FUNCTIONS.set(current)


def called_functions(text: str) -> set[str]:
    """Names of the functions an expression calls (for the checks before saving)."""
    try:
        tree = compile_expression(text)
    except JExprError:
        return set()
    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, tuple):
            if node and node[0] == "fn":
                found.add(node[1])
            for part in node[1:]:
                walk(part)
        elif isinstance(node, list):
            for part in node:
                walk(part)
    walk(tree)
    return found


class Lambda:
    """c -> expression: one input, run by the list methods (map, filter) below."""

    def __init__(self, evaluator: "Evaluator", name: str, body: Any):
        self.evaluator, self.name, self.body = evaluator, name, body

    def __call__(self, value: Any) -> Any:
        outer = self.evaluator.local_values
        self.evaluator.local_values = {**outer, self.name: value}
        try:
            return self.evaluator.run(self.body)          # its steps count towards the same limit
        finally:
            self.evaluator.local_values = outer


class Collector:
    """Collectors.joining(...) (parts is its text) or Collectors.toList() (parts is None)."""

    def __init__(self, parts: list[str] | None):
        self.parts = parts


class Cursor:
    """list.iterator()"""

    def __init__(self, items: list):
        self.items, self.at = items, 0

    def hasNext(self) -> bool:  # noqa: N802 - the Java name
        return self.at < len(self.items)

    def next(self) -> Any:
        if not self.hasNext():
            raise JExprError("the list is empty (nothing was chosen)")
        self.at += 1
        return self.items[self.at - 1]


class Stream:
    """java.util.stream.Stream over a list: the steps reports use to build text from a list of codes."""

    def __init__(self, items: list):
        self.items = items

    def call(self, method: str, args: list) -> Any:
        items = self.items
        if method in ("map", "filter") and len(args) == 1 and isinstance(args[0], Lambda):
            work = args[0]
            return Stream([work(item) for item in items] if method == "map" else [item for item in items if _truthy(work(item))])
        if method in ("skip", "limit") and len(args) == 1:
            count = int(to_number(args[0]))
            if count < 0:
                raise JExprError(f"{method}() needs 0 or more")
            return Stream(items[count:] if method == "skip" else items[:count])
        if method == "distinct" and not args:
            return Stream([item for index, item in enumerate(items) if item not in items[:index]])
        if method == "sorted" and not args:
            return Stream(sorted(items, key=java_str))
        if method == "count" and not args:
            return len(items)
        if method == "toList" and not args:
            return list(items)
        if method == "collect" and len(args) == 1 and isinstance(args[0], Collector):
            if args[0].parts is None:
                return list(items)
            between, before, after = (args[0].parts + ["", "", ""])[:3]
            return _cap(before + between.join(java_str(item) for item in items) + after)
        raise JExprError(f".stream().{method}() is not supported")


def fixed_text(text: str) -> str:
    """The text an expression always has in its result: "Edith-" + … + "-Workflows" gives Edith-Workflows
    ("" when that is not known). Used to see that a computed collection name keeps a fixed shape."""
    def walk(node: Any) -> str:
        if node[0] == "lit" and isinstance(node[1], str):
            return node[1]
        if node[0] == "bin" and node[1] == "+":
            return walk(node[2]) + walk(node[3])
        return ""
    try:
        return walk(compile_expression(text))
    except (JExprError, RecursionError):
        return ""


class Evaluator:
    def __init__(self, resolve: Callable[[str, str], Any], local_values: dict[str, Any] | None = None, depth: int = 0):
        self.resolve = resolve
        self.steps = 0
        self.local_values = local_values or {}
        self.depth = depth

    def call_custom(self, name: str, args: list) -> Any:
        function = _FUNCTIONS.get().get(name)
        if function is None:
            from backend.app.expressions import functions  # noqa: PLC0415 - it needs this module first
            if name in functions.FUNCTIONS:
                return functions.FUNCTIONS[name](*args)
            raise JExprError(f"Unknown function {name}() — add it under Formulas → Custom Functions")
        params, tree = function
        if len(args) != len(params):
            raise JExprError(f"{name}() needs {len(params)} value(s), got {len(args)}")
        if self.depth >= MAX_CALL_DEPTH:
            raise JExprError(f"{name}() calls functions too deeply (a function may be calling itself)")
        inner = Evaluator(self.resolve, dict(zip(params, args)), self.depth + 1)
        result = inner.run(tree)
        self.steps += inner.steps
        return result

    def run(self, node) -> Any:
        self.steps += 1
        if self.steps > 20000:
            raise JExprError("The expression is too expensive to evaluate")
        kind = node[0]
        if kind == "lit":
            return node[1]
        if kind == "ref":
            return self.resolve(node[1], node[2])
        if kind == "cond":
            return self.run(node[2]) if _truthy(self.run(node[1])) else self.run(node[3])
        if kind == "or":
            return True if _truthy(self.run(node[1])) else _truthy(self.run(node[2]))
        if kind == "and":
            return _truthy(self.run(node[2])) if _truthy(self.run(node[1])) else False
        if kind == "not":
            return not _truthy(self.run(node[1]))
        if kind == "neg":
            return -to_number(self.run(node[1]))
        if kind == "cmp":
            op, left, right = node[1], self.run(node[2]), self.run(node[3])
            if op == "==":
                return _equal(left, right)
            if op == "!=":
                return not _equal(left, right)
            a, b = to_number(left), to_number(right)
            return {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]
        if kind == "bin":
            return _arith(node[1], self.run(node[2]), self.run(node[3]))
        if kind == "new":
            return self.construct(node[1], [self.run(a) for a in node[2]])
        if kind == "static":
            return self.static(node[1], node[2], [self.run(a) for a in node[3]])
        if kind == "call":
            return self.call(self.run(node[1]), node[2], [self.run(a) for a in node[3]])
        if kind == "index":
            return _index(self.run(node[1]), self.run(node[2]))
        if kind == "length":
            items = self.run(node[1])
            if not isinstance(items, (list, tuple)):
                raise JExprError(".length is only supported on a list (a text needs .length())")
            return len(items)
        if kind == "lambda":
            return Lambda(self, node[1], node[2])
        if kind == "local":
            return self.local_values.get(node[1])
        if kind == "fn":
            if node[1] == "IF" and "IF" not in _FUNCTIONS.get():       # only the part that is needed is worked out
                if len(node[2]) != 3:
                    raise JExprError('IF() needs a condition and two values, e.g. IF($F{A} > 0, "Yes", "No")')
                return self.run(node[2][1] if _truthy(self.run(node[2][0])) else node[2][2])
            return self.call_custom(node[1], [self.run(a) for a in node[2]])
        raise JExprError(f"Unknown node {kind}")

    def construct(self, cls: str, args: list) -> Any:
        if cls == "Date":
            return datetime.now(timezone.utc).replace(tzinfo=None) if not args else to_datetime(args[0])
        if cls == "GregorianCalendar":
            return _gregorian(args)
        if cls == "DecimalFormat":
            return DecimalFormatter(str(args[0]))
        if cls == "SimpleDateFormat":
            return DateFormatter(str(args[0]))
        if cls in ("Double", "Float", "BigDecimal"):
            return float(to_number(args[0]))
        if cls in ("Integer", "Long"):
            return int(to_number(args[0]))
        if cls == "String":
            return java_str(args[0]) if args else ""
        if cls == "ArrayList" and len(args) <= 1:
            return list(args[0]) if args and isinstance(args[0], (list, tuple)) else []
        if cls == "ByteArrayInputStream" and len(args) == 1:
            return args[0]                               # the bytes themselves (an image reads them)
        raise JExprError(f"new {cls} is not supported")

    def static(self, cls: str, method: str, args: list) -> Any:
        if cls in ("Double", "Float", "BigDecimal") and method in ("parseDouble", "valueOf", "parseFloat"):
            return float(to_number(args[0]))
        if cls in ("Integer", "Long", "Short") and method in ("parseInt", "valueOf", "parseLong"):
            number = to_number(args[0])
            if isinstance(number, float) and number != int(number):
                raise JExprError("Integer parse: decimal value")
            return int(number)
        if cls == "String" and method == "valueOf":
            return java_str(args[0])
        if cls == "String" and method == "join" and args:
            parts = args[1] if len(args) == 2 and isinstance(args[1], (list, tuple)) else args[1:]
            return _cap(java_str(args[0]).join(java_str(part) for part in parts))
        if (cls, method) in (("Arrays", "asList"), ("Arrays", "stream"), ("List", "of")):
            items = list(args[0]) if len(args) == 1 and isinstance(args[0], (list, tuple)) else args
            return Stream(items) if method == "stream" else items
        if cls == "Collections" and method in ("emptyList", "singletonList"):
            return list(args)
        if cls == "Collectors" and method in ("joining", "toList"):
            return Collector([java_str(arg) for arg in args] if method == "joining" else None)
        if cls == "Base64" and method in ("getDecoder", "getMimeDecoder", "getUrlDecoder") and not args:
            return Base64Decoder()
        if cls == "Base64" and method == "decodeBase64" and len(args) == 1:
            return Base64Decoder().decode(args[0])
        if cls == "Boolean" and method in ("parseBoolean", "valueOf"):
            return str(args[0]).strip().lower() == "true"
        if cls == "DateTimeFormatter" and method == "ofPattern" and args:
            return DateFormatter(str(args[0]))
        if cls in _TIME_CLASSES and method == "now":
            moment = datetime.now(timezone.utc).replace(tzinfo=None)
            return datetime(moment.year, moment.month, moment.day) if cls == "LocalDate" else moment
        if cls in _TIME_CLASSES and method == "parse" and args:
            if args[0] is None:
                return None
            moment = args[1].parse(args[0]) if len(args) > 1 and isinstance(args[1], DateFormatter) else to_datetime(args[0])
            return datetime(moment.year, moment.month, moment.day) if cls == "LocalDate" else moment
        if cls == "Math":
            numbers = [to_number(a) for a in args]
            table = {
                "abs": lambda x: abs(x), "floor": lambda x: float(math.floor(x)), "ceil": lambda x: float(math.ceil(x)),
                "round": lambda x: int(math.floor(x + 0.5)), "sqrt": lambda x: math.sqrt(x) if x >= 0 else math.nan,
                "max": lambda x, y: max(x, y), "min": lambda x, y: min(x, y), "pow": _java_pow,
            }
            if method in table:
                return table[method](*numbers)
        raise JExprError(f"{cls}.{method}() is not supported")

    def call(self, target: Any, method: str, args: list) -> Any:
        if isinstance(target, DecimalFormatter) and method == "format":
            return target.format(args[0])
        if isinstance(target, DateFormatter) and method in ("format", "parse"):
            return getattr(target, method)(args[0])
        if isinstance(target, Base64Decoder) and method == "decode" and len(args) == 1:
            return target.decode(args[0])
        if target is None:
            raise JExprError(f".{method}() called on null")
        if isinstance(target, Calendar):
            if method == "getTime":
                return target.moment
            raise JExprError(f"GregorianCalendar.{method}() is not supported")
        if isinstance(target, (date, datetime)):
            moment = to_datetime(target)
            if method in _DATE_METHODS and not args:
                return _DATE_METHODS[method](moment)
            if method == "format" and len(args) == 1 and isinstance(args[0], DateFormatter):
                return args[0].format(moment)               # java.time: date.format(DateTimeFormatter.ofPattern(…))
            if method in ("toLocalDate",):
                return datetime(moment.year, moment.month, moment.day)
            if method in ("toLocalDateTime", "toInstant", "toDate"):
                return moment
            if method in ("plusDays", "minusDays", "plusHours", "minusHours", "plusMinutes", "minusMinutes") and len(args) == 1:
                unit = {"Days": "days", "Hours": "hours", "Minutes": "minutes"}[method[4:] if method.startswith("plus") else method[5:]]
                amount = to_number(args[0]) * (1 if method.startswith("plus") else -1)
                return moment + timedelta(**{unit: amount})
            if method in ("getYear", "getMonthValue", "getDayOfMonth", "getHour", "getMinute") and not args:
                return {"getYear": moment.year, "getMonthValue": moment.month, "getDayOfMonth": moment.day,
                        "getHour": moment.hour, "getMinute": moment.minute}[method]
            if method in ("before", "after") and len(args) == 1:
                other = to_datetime(args[0])
                return moment < other if method == "before" else moment > other
        if isinstance(target, str):
            if method == "substring":
                return _substring(target, *args)
            if method in _STRING_METHODS:
                return _STRING_METHODS[method](target, *args)
        if isinstance(target, (list, tuple)):
            if method == "get" and len(args) == 1:
                index = args[0]
                if not _is_num(index) or int(index) != index or not 0 <= int(index) < len(target):
                    raise JExprError("List.get(): index out of range")
                return target[int(index)]
            if method == "stream" and not args:
                return Stream(list(target))
            if method == "iterator" and not args:
                return Cursor(list(target))
            if method in _LIST_METHODS:
                return _LIST_METHODS[method](target, *args)
        if isinstance(target, Stream):
            return target.call(method, args)
        if isinstance(target, Cursor) and method in ("next", "hasNext") and not args:
            return getattr(target, method)()
        if isinstance(target, dict) and method in _MAP_METHODS:
            return _MAP_METHODS[method](target, *args)
        if _is_num(target) and method in ("intValue", "longValue", "shortValue"):
            return int(target)
        if _is_num(target) and method in ("doubleValue", "floatValue"):
            return float(target)
        if method == "toString":
            return java_str(target)
        if method == "equals":
            return _equal(target, args[0])
        raise JExprError(f".{method}() is not supported")


def evaluate(text: str, resolve: Callable[[str, str], Any]) -> Any:
    """Compile (cached) and evaluate. Raises JExprError on any failure."""
    try:
        return Evaluator(resolve).run(compile_expression(text))
    except JExprError:
        raise
    except RecursionError as error:
        raise JExprError("The expression is nested too deeply") from error
    except (ArithmeticError, ValueError, TypeError, IndexError, KeyError) as error:
        # Row data must never crash the whole report: a Python runtime error becomes a blank cell,
        # like a classic expression exception would only affect that expression.
        raise JExprError(f"Expression runtime error: {type(error).__name__}") from error
