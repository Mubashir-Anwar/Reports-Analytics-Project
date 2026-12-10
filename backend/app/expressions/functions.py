"""Functions every report can use in its expressions: CONCATENATE(a, b), SUBSTITUTE(text, old, new), IF(test, a, b) ...

They are the built-in functions of classic report designers, so a .jrxml that uses them works after the upload. A
report's own function (Formulas → Custom Functions) with the same name is used instead. An empty value (null) gives an
empty value back, as in the classic designer; wrong input raises JExprError and the cell stays blank.

CATALOG lists them for the Expression Editor: (name, example, what it does).
"""
from __future__ import annotations

import calendar
import math
import random
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from backend.app.expressions import jexpr
from backend.app.expressions.jexpr import JExprError, java_str, to_datetime, to_number

FUNCTIONS: dict[str, Callable[..., Any]] = {}
CATALOG: list[tuple[str, str, str]] = []
MAX_REPEAT = 100_000


def function(example: str, note: str, *, nulls: bool = False, name: str = ""):
    """Register a function. A null among the values gives null back, unless nulls=True (it handles null itself)."""
    def register(fn: Callable[..., Any]) -> Callable[..., Any]:
        key = name or fn.__name__

        def call(*args: Any) -> Any:
            if not nulls and any(arg is None for arg in args):
                return None
            try:
                return fn(*args)
            except TypeError:
                raise JExprError(f"{key}() was given the wrong number or kind of values, e.g. {example}") from None
            except (OverflowError, ValueError) as error:
                raise error if isinstance(error, JExprError) else JExprError(f"{key}(): {error}") from None
        FUNCTIONS[key] = call
        CATALOG.append((key, example, note))
        return fn
    return register


def _whole(value: Any) -> int:
    return int(to_number(value))


def _flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    raise JExprError("A condition must be true or false")


def _numbers(values: tuple[Any, ...]) -> list[int | float]:
    flat: list[Any] = []
    for value in values:
        flat.extend(value if isinstance(value, (list, tuple)) else [value])
    return [to_number(value) for value in flat if value is not None]


def _text(value: str) -> str:
    return jexpr._cap(value)


# ------------------------------------------------------------------ text
@function('CONCATENATE($F{First}, " ", $F{Last})', "Puts texts together (an empty value adds nothing)", nulls=True)
def CONCATENATE(*values):  # noqa: N802 - the names people write in expressions
    return _text("".join("" if value is None else java_str(value) for value in values))


@function('SUBSTITUTE($F{Comment}, "<br>", "")', "Replaces a text with another; a 4th value says which occurrence")
def SUBSTITUTE(text, old, new, occurrence=None):  # noqa: N802
    text, old, new = java_str(text), java_str(old), java_str(new)
    if not old:
        return text
    if occurrence is None:
        return _text(text.replace(old, new))
    wanted, at = _whole(occurrence), -len(old)
    if wanted < 1:
        raise JExprError("SUBSTITUTE(): the occurrence starts at 1")
    for _ in range(wanted):
        at = text.find(old, at + len(old))
        if at < 0:
            return text
    return _text(text[:at] + new + text[at + len(old):])


@function("REPLACE($F{Code}, 1, 3, \"***\")", "Replaces some letters by position (the first letter is 1)")
def REPLACE(text, start, count, new):  # noqa: N802
    text, start, count = java_str(text), _whole(start), max(0, _whole(count))
    if start < 1:
        raise JExprError("REPLACE(): the position starts at 1")
    return _text(text[:start - 1] + java_str(new) + text[start - 1 + count:])


@function("LEFT($F{Name}, 3)", "The first letters of a text")
def LEFT(text, count=1):  # noqa: N802
    return java_str(text)[:max(0, _whole(count))]


@function("RIGHT($F{Name}, 3)", "The last letters of a text")
def RIGHT(text, count=1):  # noqa: N802
    text, count = java_str(text), max(0, _whole(count))
    return text[-count:] if count else ""


@function("MID($F{Code}, 2, 4)", "Letters from the middle: the first letter is 1, then how many")
def MID(text, start, count):  # noqa: N802
    start = _whole(start)
    if start < 1:
        raise JExprError("MID(): the position starts at 1")
    return java_str(text)[start - 1:start - 1 + max(0, _whole(count))]


@function("LEN($F{Name})", "How many letters a text has")
def LEN(text):  # noqa: N802
    return len(java_str(text))


@function("UPPER($F{Name})", "Text in capitals")
def UPPER(text):  # noqa: N802
    return java_str(text).upper()


@function("LOWER($F{Name})", "Text in small letters")
def LOWER(text):  # noqa: N802
    return java_str(text).lower()


@function("PROPER($F{Name})", "The first letter of every word in capitals")
def PROPER(text):  # noqa: N802
    return re.sub(r"[^\W\d_]+", lambda m: m.group(0)[0].upper() + m.group(0)[1:].lower(), java_str(text))


@function("TRIM($F{Name})", "Removes spaces at both ends, and more than one space between words")
def TRIM(text):  # noqa: N802
    return re.sub(r" {2,}", " ", java_str(text).strip())


@function("LTRIM($F{Name})", "Removes spaces at the start")
def LTRIM(text):  # noqa: N802
    return java_str(text).lstrip()


@function("RTRIM($F{Name})", "Removes spaces at the end")
def RTRIM(text):  # noqa: N802
    return java_str(text).rstrip()


@function("CLEAN($F{Comment})", "Removes characters that cannot be printed")
def CLEAN(text):  # noqa: N802
    return "".join(char for char in java_str(text) if char.isprintable())


@function('REPT("*", 5)', "Repeats a text")
def REPT(text, count):  # noqa: N802
    text, count = java_str(text), max(0, _whole(count))
    if len(text) * count > MAX_REPEAT:
        raise JExprError("The result is too large")
    return text * count


@function('FIND("-", $F{Code})', "Where a text is found (1 = the first letter, 0 = not there); capitals matter")
def FIND(wanted, text, start=1):  # noqa: N802
    return java_str(text).find(java_str(wanted), max(0, _whole(start) - 1)) + 1


@function('SEARCH("total", $F{Note})', "Like FIND, but capitals do not matter")
def SEARCH(wanted, text, start=1):  # noqa: N802
    return java_str(text).lower().find(java_str(wanted).lower(), max(0, _whole(start) - 1)) + 1


@function('EXACT($F{A}, $F{B})', "true when two texts are the same, capitals included")
def EXACT(left, right):  # noqa: N802
    return java_str(left) == java_str(right)


@function('TEXT($F{Amount}, "#,##0.00")', "A number or date as text in a format")
def TEXT(value, pattern):  # noqa: N802
    if isinstance(value, datetime) or (isinstance(value, str) and re.match(r"\d{4}-\d{2}-\d{2}", value)):
        return jexpr.DateFormatter(str(pattern)).format(value)
    return jexpr.DecimalFormatter(str(pattern)).format(value)


@function("FIXED($F{Amount}, 2)", "A number as text with so many decimals; a 3rd value true leaves the commas out")
def FIXED(value, decimals=2, plain=False):  # noqa: N802
    places = _whole(decimals)
    if not 0 <= places <= 20:
        raise JExprError("FIXED(): 0 to 20 decimals")
    return f"{to_number(value):{'' if plain else ','}.{places}f}"


@function("T($F{Name})", "The value when it is a text, else an empty text", nulls=True)
def T(value):  # noqa: N802
    return value if isinstance(value, str) else ""


@function("CHAR(65)", "The character of a code")
def CHAR(code):  # noqa: N802
    code = _whole(code)
    if not 0 < code < 0x110000 or 0xD800 <= code <= 0xDFFF:
        raise JExprError("CHAR(): not a character code")
    return chr(code)


@function('CODE("A")', "The code of the first character")
def CODE(text):  # noqa: N802
    text = java_str(text)
    if not text:
        raise JExprError("CODE(): the text is empty")
    return ord(text[0])


@function("BASE(255, 16)", "A number in another base; a 3rd value is the least number of digits")
def BASE(number, radix, digits=0):  # noqa: N802
    value, radix = _whole(number), _whole(radix)
    if not 2 <= radix <= 36:
        raise JExprError("BASE(): the base is 2 to 36")
    out, rest = "", abs(value)
    while rest:
        rest, digit = divmod(rest, radix)
        out = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"[digit] + out
    return ("-" if value < 0 else "") + (out or "0").rjust(min(_whole(digits), 100), "0")


@function("DOUBLE_VALUE($F{Amount})", "A text as a number with decimals")
def DOUBLE_VALUE(value):  # noqa: N802
    return float(to_number(value))


@function("INTEGER_VALUE($F{Count})", "A text as a whole number")
def INTEGER_VALUE(value):  # noqa: N802
    return _whole(value)


FUNCTIONS["FLOAT_VALUE"] = FUNCTIONS["DOUBLE_VALUE"]
FUNCTIONS["LONG_VALUE"] = FUNCTIONS["INTEGER_VALUE"]


# ------------------------------------------------------------------ conditions (IF itself: jexpr.Evaluator, it only works out the part it needs)
CATALOG.append(("IF", 'IF($F{Amount} > 0, "Yes", "No")', "One of two values"))


@function('AND($F{A} > 1, $F{B} > 1)', "true when every condition is true")
def AND(*values):  # noqa: N802
    return all([_flag(value) for value in values])


@function('OR($F{A} > 1, $F{B} > 1)', "true when one of the conditions is true")
def OR(*values):  # noqa: N802
    return any([_flag(value) for value in values])


@function('NOT($F{A} > 1)', "The opposite of a condition")
def NOT(value):  # noqa: N802
    return not _flag(value)


@function('EQUALS($F{A}, $F{B})', "true when two values are the same", nulls=True)
def EQUALS(left, right):  # noqa: N802
    return jexpr._equal(left, right)


@function("TRUE()", "true")
def TRUE():  # noqa: N802
    return True


@function("FALSE()", "false")
def FALSE():  # noqa: N802
    return False


# ------------------------------------------------------------------ numbers
@function("ABS($F{Amount})", "The number without its minus sign")
def ABS(value):  # noqa: N802
    return abs(to_number(value))


@function("INT($F{Amount})", "The whole part of a number")
def INT(value):  # noqa: N802
    return _whole(value)


@function("SUM($F{A}, $F{B})", "Adds numbers (empty ones are left out)", nulls=True)
def SUM(*values):  # noqa: N802
    return sum(_numbers(values))


@function("PRODUCT($F{A}, $F{B})", "Multiplies numbers (empty ones are left out)", nulls=True)
def PRODUCT(*values):  # noqa: N802
    return math.prod(_numbers(values))


@function("AVERAGE($F{A}, $F{B})", "The average of numbers (empty ones are left out)", nulls=True)
def AVERAGE(*values):  # noqa: N802
    found = _numbers(values)
    return sum(found) / len(found) if found else None


@function("MAX($F{A}, $F{B})", "The largest number", nulls=True)
def MAX(*values):  # noqa: N802
    return max(_numbers(values), default=None)


@function("MIN($F{A}, $F{B})", "The smallest number", nulls=True)
def MIN(*values):  # noqa: N802
    return min(_numbers(values), default=None)


@function("POWER($F{A}, 2)", "A number to a power")
def POWER(value, exponent):  # noqa: N802
    return jexpr._java_pow(float(to_number(value)), float(to_number(exponent)))


@function("SQRT($F{A})", "The square root")
def SQRT(value):  # noqa: N802
    number = to_number(value)
    return math.sqrt(number) if number >= 0 else math.nan


@function("SIGN($F{A})", "1, 0 or -1: above, at or below zero")
def SIGN(value):  # noqa: N802
    number = to_number(value)
    return (number > 0) - (number < 0)


@function("FACT(5)", "1 × 2 × 3 … up to the number")
def FACT(value):  # noqa: N802
    number = _whole(value)
    if not 0 <= number <= 170:
        raise JExprError("FACT(): 0 to 170")
    return math.factorial(number)


@function("ISEVEN($V{REPORT_COUNT})", "true for an even number")
def ISEVEN(value):  # noqa: N802
    return _whole(value) % 2 == 0


@function("ISODD($V{REPORT_COUNT})", "true for an odd number")
def ISODD(value):  # noqa: N802
    return _whole(value) % 2 == 1


@function("RAND()", "A random number from 0 to 1")
def RAND():  # noqa: N802
    return random.random()  # noqa: S311 - a number to print, not a secret


@function("RANDBETWEEN(1, 10)", "A random whole number between two numbers")
def RANDBETWEEN(low, high):  # noqa: N802
    return random.randint(_whole(low), _whole(high))  # noqa: S311


# ------------------------------------------------------------------ dates
def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _day(value: Any) -> datetime:
    moment = to_datetime(value)
    return datetime(moment.year, moment.month, moment.day)


def _add_months(moment: datetime, months: int) -> datetime:
    index = moment.year * 12 + moment.month - 1 + months
    year, month = index // 12, index % 12 + 1
    if not 1 <= year <= 9999:
        raise JExprError("The date is out of range")
    return moment.replace(year=year, month=month, day=min(moment.day, calendar.monthrange(year, month)[1]))


def _months_between(start: Any, end: Any) -> int:
    first, last = to_datetime(start), to_datetime(end)
    if last < first:
        return -_months_between(last, first)
    months = (last.year - first.year) * 12 + last.month - first.month
    return months - 1 if _add_months(first, months) > last else months


@function("TODAY()", "The date today")
def TODAY():  # noqa: N802
    return _day(_now())


@function("NOW()", "The date and time now")
def NOW():  # noqa: N802
    return _now()


@function("YEAR($F{Date})", "The year of a date")
def YEAR(value):  # noqa: N802
    return to_datetime(value).year


@function("MONTH($F{Date})", "The month of a date, 1 to 12")
def MONTH(value):  # noqa: N802
    return to_datetime(value).month


@function("DAY($F{Date})", "The day of the month")
def DAY(value):  # noqa: N802
    return to_datetime(value).day


@function("HOUR($F{Date})", "The hour, 0 to 23")
def HOUR(value):  # noqa: N802
    return to_datetime(value).hour


@function("MINUTE($F{Date})", "The minutes")
def MINUTE(value):  # noqa: N802
    return to_datetime(value).minute


@function("SECOND($F{Date})", "The seconds")
def SECOND(value):  # noqa: N802
    return to_datetime(value).second


@function("WEEKDAY($F{Date})", "The day of the week, Sunday = 1; with true as the 2nd value Monday = 1")
def WEEKDAY(value, monday_first=False):  # noqa: N802
    day = to_datetime(value).isoweekday()
    return day if _flag(monday_first) else day % 7 + 1


@function("WEEKNUM($F{Date})", "The week of the year")
def WEEKNUM(value):  # noqa: N802
    return to_datetime(value).isocalendar()[1]


@function('DATE(2026, 12, 31)', "A date from year, month and day")
def DATE(year, month, day):  # noqa: N802
    first = _add_months(datetime(_whole(year), 1, 1), _whole(month) - 1)
    return first + timedelta(days=_whole(day) - 1)


@function('DATEVALUE("2026-12-31")', "A text as a date")
def DATEVALUE(value, pattern="yyyy-MM-dd"):  # noqa: N802
    if isinstance(value, str) and pattern != "yyyy-MM-dd":
        return jexpr.DateFormatter(str(pattern)).parse(value)
    return to_datetime(value)


@function('DATEFORMAT($F{Date}, "dd-MM-yyyy")', "A date as text in a format")
def DATEFORMAT(value, pattern):  # noqa: N802
    return jexpr.DateFormatter(str(pattern)).format(value)


@function("TIME(9, 30, 0)", "A time of day as text; a 4th value is the format")
def TIME(hour, minute, second, pattern="HH:mm:ss"):  # noqa: N802
    return jexpr.DateFormatter(str(pattern)).format(datetime(2000, 1, 1, _whole(hour), _whole(minute), _whole(second)))


@function("EDATE($F{Date}, 3)", "The date so many months later (or earlier with a minus)")
def EDATE(value, months):  # noqa: N802
    return _add_months(to_datetime(value), _whole(months))


@function("DAYS($F{From}, $F{To})", "Days between two dates")
def DAYS(start, end):  # noqa: N802
    return (_day(end) - _day(start)).days


@function("WEEKS($F{From}, $F{To})", "Full weeks between two dates")
def WEEKS(start, end):  # noqa: N802
    return int((_day(end) - _day(start)).days / 7)


@function("MONTHS($F{From}, $F{To})", "Full months between two dates")
def MONTHS(start, end):  # noqa: N802
    return _months_between(start, end)


@function("YEARS($F{From}, $F{To})", "Full years between two dates")
def YEARS(start, end):  # noqa: N802
    return int(_months_between(start, end) / 12)


@function("DAYS360($F{From}, $F{To})", "Days between two dates in a year of 12 months of 30 days")
def DAYS360(start, end):  # noqa: N802
    first, last = to_datetime(start), to_datetime(end)
    from_day = min(first.day, 30)
    to_day = 30 if last.day == 31 and from_day == 30 else last.day
    return (last.year - first.year) * 360 + (last.month - first.month) * 30 + to_day - from_day


@function("NETWORKDAYS($F{From}, $F{To})", "Working days (Monday to Friday) between two dates, both included")
def NETWORKDAYS(start, end):  # noqa: N802
    first, last, sign = _day(start), _day(end), 1
    if last < first:
        first, last, sign = last, first, -1
    weeks, extra = divmod((last - first).days + 1, 7)
    return sign * (weeks * 5 + sum((first + timedelta(days=n)).weekday() < 5 for n in range(extra)))


@function("WORKDAY($F{Date}, 5)", "The date so many working days later")
def WORKDAY(value, days):  # noqa: N802
    moment, left = to_datetime(value), _whole(days)
    if abs(left) > 20_000:
        raise JExprError("WORKDAY(): at most 20,000 days")
    step = timedelta(days=1 if left > 0 else -1)
    left = abs(left)
    while left:
        moment += step
        left -= moment.weekday() < 5
    return moment


@function("DAYSINMONTH($F{Date})", "How many days the month has")
def DAYSINMONTH(value):  # noqa: N802
    moment = to_datetime(value)
    return calendar.monthrange(moment.year, moment.month)[1]


@function("DAYSINYEAR($F{Date})", "How many days the year has")
def DAYSINYEAR(value):  # noqa: N802
    return 366 if calendar.isleap(to_datetime(value).year) else 365


@function("WEEKSINYEAR($F{Date})", "How many weeks the year has")
def WEEKSINYEAR(value):  # noqa: N802
    return datetime(to_datetime(value).year, 12, 28).isocalendar()[1]


@function("ISLEAPYEAR($F{Date})", "true in a year of 366 days")
def ISLEAPYEAR(value):  # noqa: N802
    return calendar.isleap(to_datetime(value).year)


NAMES = frozenset(FUNCTIONS) | {"IF"}
