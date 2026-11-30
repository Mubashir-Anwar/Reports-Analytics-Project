"""The list of what an import converts (backend/app/importers/supported.py): it follows the importers' own tables, a
scan of one file agrees with what the import really does, the routes need the right sign-in, and no other product is
named."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.analytics import powerbi  # noqa: E402
from backend.app.importers import jrxml, supported  # noqa: E402
from test_analytics import bi  # noqa: E402,F401 - the signed-in Analytics fixture
from test_workspace_and_server import ADMIN, client, token  # noqa: E402,F401

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "abpl_accounts_opened.jrxml"
NS = 'xmlns="http://jasperreports.sourceforge.net/jasperreports" xmlns:jr="http://jasperreports.sourceforge.net/jasperreports/components"'


def element(kind, inner="", y=0):
    return f'<{kind}><reportElement x="0" y="{y}" width="100" height="16"/>{inner}</{kind}>'


def report(detail, *, extra=""):
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<jasperReport {NS} name="Check" pageWidth="595" pageHeight="842" columnWidth="555">
  <queryString language="MongoDbQuery"><![CDATA[{{ "collectionName": "orders", "findQuery": {{}} }}]]></queryString>
  <field name="Name" class="java.lang.String"/>
  <field name="Amount" class="java.lang.Double"/>
  {extra}
  <detail><band height="200">{detail}</band></detail>
</jasperReport>'''


def found(scan):
    return {item["key"]: (item["status"], item["count"]) for item in scan["found"]}


def all_items():
    return [item for part in supported.catalog().values() for section in part["sections"] for item in section["items"]]


def test_the_list_follows_the_importers_tables():
    items = all_items()
    keys = [item["key"] for item in items]
    assert len(keys) == len(set(keys))
    assert {item["status"] for item in items} <= {"yes", "partly", "no"}
    index = {item["key"]: item for item in items}
    for tag in jrxml.ELEMENTS:
        assert index[f"element:{tag}"]["status"] == "yes"
    for band in jrxml.BANDS:
        assert index[f"band:{band}"]["status"] == "yes"
    for calc in jrxml.CALC_MAP:
        assert index[f"calc:{calc}"]["status"] == "yes"
    for kind, (_ours, _options, note) in powerbi.VISUAL_TYPES.items():
        assert index[f"visual:{kind}"]["status"] == ("partly" if note else "yes")
        assert not note or index[f"visual:{kind}"]["note"] == note
    assert all(item["status"] == "yes" or item["note"] for item in items if not item["key"].startswith("link:other"))


def test_no_other_product_is_named():
    text = json.dumps(supported.catalog()).lower()
    for name in ("power bi", "powerbi", "jasper", "tableau", "crystal", "microsoft", "excel", "studio"):
        assert name not in text, name


def test_what_the_scan_calls_left_out_the_import_leaves_out():
    left_out = ["frame", "subreport", "crosstab", "ellipse", "break", "genericElement"]
    detail = "".join(element(kind, y=20 * n) for n, kind in enumerate(left_out))
    detail += element("frame", element("textField", "<textFieldExpression><![CDATA[$F{Name}]]></textFieldExpression>"))
    detail += '<barChart><chart><reportElement x="0" y="0" width="100" height="50"/></chart></barChart>'
    detail += element("staticText", "<text><![CDATA[Total]]></text>", y=150)
    detail += element("textField", '<textFieldExpression><![CDATA["Name: " + $F{Name}]]></textFieldExpression>', y=170)
    detail += element("textField", '<textFieldExpression><![CDATA[new java.text.DecimalFormat("#,##0").format($F{Amount})]]></textFieldExpression>', y=180)
    text = report(detail, extra='<variable name="Total" class="java.lang.Double" calculation="Sum"><variableExpression><![CDATA[$F{Amount}]]></variableExpression></variable>'
                                 '<variable name="Odd" class="java.lang.Double" calculation="StandardDeviation"><variableExpression><![CDATA[$F{Amount}]]></variableExpression></variable>')
    scan = found(supported.scan_jrxml(text))
    for kind in left_out:
        assert scan[f"element:{kind}"][0] == "no"
    assert scan["element:frame"] == ("no", 2)
    assert scan["element:chart"] == ("no", 1)
    assert scan["element:staticText"] == ("yes", 1) and scan["element:textField"] == ("yes", 2)   # the one in the frame goes with it
    assert scan["expr:simple"] == ("yes", 1) and scan["expr:pattern"] == ("yes", 1)
    assert scan["calc:Sum"] == ("yes", 1) and scan["calc:StandardDeviation"] == ("no", 1)
    assert scan["query:MongoDbQuery"] == ("yes", 1) and scan["data:field"] == ("yes", 2) and scan["band:detail"] == ("yes", 1)

    result = jrxml.import_jrxml(text)
    warnings = " ".join(result["warnings"])
    for kind in left_out:
        assert f"'{kind}' element is not supported" in warnings
    assert "'barChart' element is not supported" in warnings and "Variable Odd" in warnings
    kinds = [el["type"] for el in result["design"]["bands"]["detail"]["elements"]] if "bands" in result["design"] else \
        [el["type"] for el in result["design"]["detail"]["elements"]]
    assert sorted(kinds) == ["staticText", "textField", "textField"]


def test_a_real_report_file():
    scan = supported.scan_jrxml(FIXTURE.read_text(encoding="utf-8"))
    items = found(scan)
    assert scan["summary"]["no"] == 0 and items["component:table"][0] == "partly"
    assert items["query:MongoDbQuery"][0] == "yes" and items["data:field"][1] >= 1
    assert scan["summary"]["yes"] == sum(n for status, n in items.values() if status == "yes")


@pytest.mark.parametrize("text", ["", "<html/>", "<jasperReport", "x" * (jrxml.MAX_JRXML_BYTES + 1)])
def test_files_that_are_not_report_files(text):
    with pytest.raises(ValueError):
        supported.scan_jrxml(text)


def test_scan_of_a_dashboard_file():
    template = {"kind": "pbit", "pages": [{"name": "One", "visuals": [{"type": "card"}, {"type": "matrix"}, {"type": "textbox"},
                                                                     {"type": "map"}, {"type": "map"}]}],
                "model": {"tables": [{"name": "Orders", "columns": [{"name": "Amount", "dataType": "double"}],
                                      "measures": [{"name": "Total", "expression": "SUM(Orders[Amount])"},
                                                   {"name": "Odd", "expression": "CALCULATE(SUM(Orders[Amount]))"}]}],
                          "relationships": [{"fromTable": "Orders", "toTable": "Orders"}]}}
    scan = found(supported.scan_dashboard(template))
    assert scan["visual:card"] == ("yes", 1) and scan["visual:matrix"] == ("partly", 1)
    assert scan["visual:decorative"] == ("no", 1) and scan["visual:other:map"] == ("no", 2)
    assert scan["model:measures"] == ("yes", 1) and scan["other:otherDax"] == ("no", 1)
    assert scan["model:relationships"] == ("partly", 1) and "model:pbix" not in scan
    pbix = found(supported.scan_dashboard({**template, "kind": "pbix"}))
    assert pbix["model:pbix"] == ("no", 1) and "model:relationships" not in pbix


def test_the_routes(client):  # noqa: F811
    assert client.get("/api/admin/jrxml/supported").status_code in (401, 403)
    listed = client.get("/api/admin/jrxml/supported", headers=token(ADMIN))
    assert listed.status_code == 200 and [s["title"] for s in listed.json()["sections"]][0] == "Elements"
    made = client.post("/api/admin/jrxml/import", headers=token(ADMIN), json={"xml": FIXTURE.read_text(encoding="utf-8")})
    assert made.status_code == 200, made.text
    assert made.json()["features"]["kind"] == "jrxml" and made.json()["report"]


def test_the_dashboard_routes(bi):  # noqa: F811
    from test_powerbi import pbit
    listed = bi.get("/api/analytics/powerbi/supported")
    assert listed.status_code == 200 and listed.json()["sections"][0]["title"] == "Visuals"
    seen = bi.post("/api/analytics/powerbi/inspect", json={"content": pbit(), "name": "Sales.pbit"}).json()
    items = found(seen["features"])
    assert items["model:pages"] == ("yes", 2) and items["visual:decorative"][0] == "no"
    assert items["other:otherDax"] == ("no", 1)                       # the measure "Fancy"
