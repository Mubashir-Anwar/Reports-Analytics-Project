"""The built-in functions of report expressions (backend/app/expressions/functions.py), and very wide pages."""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT))

from backend.app.expressions import functions, jexpr  # noqa: E402
from backend.app.rendering import engine as dr  # noqa: E402
from test_fallback_and_preview import COLUMNS, DESIGN  # noqa: E402

VALUES = {"A": "Hello", "N": None, "Num": 7.5, "Text": "a<br>b<br>c", "D": datetime(2026, 1, 31, 14, 5, 9)}


def run(text):
    return jexpr.evaluate(text, lambda kind, name: VALUES[name])


@pytest.mark.parametrize("text, expected", [
    ('SUBSTITUTE($F{Text},"<br>","")', "abc"), ('SUBSTITUTE($F{Text},"<br>","-",2)', "a<br>b-c"), ('SUBSTITUTE($F{N},"a","b")', None),
    ('CONCATENATE($F{A}, " ", $F{N}, "!")', "Hello !"), ('REPLACE("abcdef",2,3,"*")', "a*ef"),
    ('LEFT($F{A},2)+RIGHT($F{A},2)+MID($F{A},2,3)', "Heloell"), ('LEN($F{A})', 5), ('UPPER($F{A})', "HELLO"), ('PROPER("ali khan")', "Ali Khan"),
    ('TRIM("  a   b ")', "a b"), ('REPT("*",3)', "***"), ('FIND("l",$F{A})', 3), ('FIND("z",$F{A})', 0), ('SEARCH("L",$F{A})', 3), ('EXACT("a","A")', False),
    ('TEXT(1234.5,"#,##0.00")', "1,234.50"), ('FIXED(1234.567,1)', "1,234.6"), ('CHAR(65)', "A"), ('CODE("A")', 65), ('BASE(255,16)', "FF"), ('T(5)', ""),
    ('IF($F{Num} > 5, "big", SQRT(null + 1))', "big"), ('IF($F{N} == null, "none", $F{N}.trim())', "none"), ('AND(true, 1 > 2)', False), ('OR(false, 2 > 1)', True),
    ('NOT(true)', False), ('EQUALS($F{A},"Hello")', True), ('ABS(-3)', 3), ('SUM(1,$F{N},2.5)', 3.5), ('MAX(1,5,2)', 5), ('AVERAGE(2,4)', 3.0), ('FACT(5)', 120),
    ('ISEVEN(4)', True), ('POWER(2,10)', 1024.0), ('YEAR($F{D})', 2026), ('WEEKDAY($F{D})', 7), ('DATEFORMAT($F{D},"dd/MM/yyyy HH:mm")', "31/01/2026 14:05"),
    ('DATEFORMAT(EDATE($F{D},1),"yyyy-MM-dd")', "2026-02-28"), ('DAYS("2026-01-01","2026-01-31")', 30), ('MONTHS("2026-01-31","2026-03-30")', 1),
    ('YEARS("2000-06-01","2026-05-31")', 25), ('NETWORKDAYS("2026-01-01","2026-01-31")', 22), ('DATEFORMAT(WORKDAY("2026-01-30",1),"yyyy-MM-dd")', "2026-02-02"),
    ('DATEFORMAT(DATE(2026,14,1),"yyyy-MM-dd")', "2027-02-01"), ('ISLEAPYEAR("2024-01-01")', True), ('DAYSINMONTH("2026-02-01")', 28), ('TIME(9,5,0)', "09:05:00"),
    ('WEEKDAY("2026-01-31", true)', 6), ('YEARS("2026-05-31","2000-06-01")', -25),
])
def test_results(text, expected):
    assert run(text) == expected


@pytest.mark.parametrize("text", ['REPT("x", 999999999)', 'CHAR(-1)', 'MID("abc",0,1)', 'SUBSTITUTE("a")', 'FACT(5000)', 'IF(true)', 'EDATE($F{D}, 999999)', 'AND("x")', 'NOPE(1)'])
def test_bad_input_is_a_blank_cell_and_never_a_crash(text):
    with pytest.raises(jexpr.JExprError):
        run(text)


def design(expression, **extra):
    element = {"type": "textField", "expression": expression, "x": 0, "y": 0, "width": 100, "height": 20}
    return {**DESIGN, "bands": {"detail": {"height": 20, "elements": [element]}}, **extra}


def test_a_design_may_use_them_and_its_own_function_wins():
    dr.validate_design(design('=CONCATENATE("a", SUBSTITUTE("b", "b", "c"))'), COLUMNS, set())
    with pytest.raises(ValueError, match=r"NOSUCH\(\) is not defined"):
        dr.validate_design(design('=NOSUCH(1)'), COLUMNS, set())
    token = jexpr._FUNCTIONS.set({})
    try:
        jexpr.use_functions([{"name": "UPPER", "params": ["x"], "body": "x + 1"}])
        assert run("UPPER(1)") == 2 and run('LOWER("A")') == "a"
    finally:
        jexpr._FUNCTIONS.reset(token)


def test_the_editor_lists_every_function():
    shown = {json.loads(line.strip().rstrip(","))[0] for line in (ROOT / "frontend/src/reportFunctions.js").read_text(encoding="utf-8").splitlines() if line.startswith("  [")}
    assert shown == {name for name, _example, _note in functions.CATALOG}
    for name, example, _note in functions.CATALOG:
        assert jexpr.check_syntax(example), example
    assert functions.NAMES - shown == {"FLOAT_VALUE", "LONG_VALUE"}


def test_a_page_wider_than_a_pdf_allows_is_drawn_smaller():
    wide = dr.validate_design(design('"x"', page={"width": 28800, "height": 595}), COLUMNS, set())
    assert wide["page"]["width"] == 28800
    pdf = dr.render_design_pdf(wide, "T", COLUMNS, [], {})
    box = re.search(rb"/MediaBox \[ ?0 0 ([\d.]+) ([\d.]+) ?\]", pdf)
    assert float(box.group(1)) == 14400 and float(box.group(2)) == 297.5
    assert len(re.findall(rb"/Type /Page\b", pdf)) == len(re.findall(rb"/Type /Page\b", dr.render_design_pdf(
        dr.validate_design(design('"x"'), COLUMNS, set()), "T", COLUMNS, [], {})))
    with pytest.raises(ValueError, match=r"page\.width"):
        dr.validate_design(design('"x"', page={"width": 100_000, "height": 595}), COLUMNS, set())


def test_a_jrxml_with_these_functions_and_a_very_wide_page_is_imported():
    from backend.app.importers.jrxml import import_jrxml  # noqa: PLC0415
    source = (ROOT / "tests/fixtures/abpl_accounts_opened.jrxml").read_text(encoding="utf-8").replace('pageWidth="870"', 'pageWidth="20000"', 1)
    changed, count = re.subn(r"(<textFieldExpression[^>]*>).*?(</textFieldExpression>)",
                             r'\1<![CDATA[CONCATENATE(SUBSTITUTE("a<br>b","<br>","-"), " ok")]]>\2', source, count=1, flags=re.S)
    assert count == 1
    result = import_jrxml(changed)
    assert result["design"]["page"]["width"] == 20000
    assert "CONCATENATE" in json.dumps(result["design"]["bands"])
