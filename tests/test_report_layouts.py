"""Designer → Choose a layout → My layouts: a design kept as a starting point, private unless shared with the team.

Guards: only the owner sees a private layout and only the owner changes or deletes one; a team layout is readable by
every Designer user; no data adapter or query is ever kept in a layout; size and name limits; the Designer right.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_access_rights import make_user, sign_in  # noqa: E402
from test_workspace_and_server import client  # noqa: E402,F401

DESIGN = {
    "page": {"width": 595, "height": 842, "margins": {"top": 30, "right": 30, "bottom": 30, "left": 30}},
    "bands": {"title": {"height": 40, "elements": [{"id": "e1", "type": "staticText", "x": 0, "y": 0, "width": 200, "height": 20, "text": "Offer letter"}]},
              "detail": {"height": 20, "elements": []}},
    "datasets": [{"name": "Lines", "connectionId": "prod-sql", "querySource": "SELECT secret FROM payroll", "fields": ["A"], "parameters": []}],
    "connectionId": "prod-sql", "querySource": "SELECT * FROM payroll",
}


def test_save_list_use_and_privacy(client):
    make_user(client, "dana", ["designer"])
    make_user(client, "eli", ["designer"])
    make_user(client, "quinn", ["query"])
    sign_in(client, "dana")
    saved = client.post("/api/designer/layouts", json={"name": "Bank offer letter", "description": "MCB style", "design": DESIGN})
    assert saved.status_code == 200, saved.text
    layout = saved.json()["layout"]
    assert layout["id"].startswith("ly_") and layout["mine"] and layout["team"] is False
    assert layout["page"] == {"width": 595, "height": 842, "elements": 1}
    full = client.get(f"/api/designer/layouts/{layout['id']}").json()["layout"]["design"]
    assert "connectionId" not in full and "querySource" not in full, "the report's own adapter and query are not kept"
    assert full["datasets"][0]["connectionId"] == "" and full["datasets"][0]["querySource"] == "" and full["datasets"][0]["fields"] == ["A"]

    sign_in(client, "eli")                                              # private: another designer does not see it
    assert client.get("/api/designer/layouts").json()["shared"] == []
    assert client.get(f"/api/designer/layouts/{layout['id']}").status_code == 404
    assert client.request("DELETE", f"/api/designer/layouts/{layout['id']}", json={}).status_code == 404

    sign_in(client, "dana")                                             # shared with the team
    assert client.put(f"/api/designer/layouts/{layout['id']}", json={"team": True}).json()["layout"]["team"] is True
    sign_in(client, "eli")
    shared = client.get("/api/designer/layouts").json()["shared"]
    assert [s["name"] for s in shared] == ["Bank offer letter"] and shared[0]["owner"] == "dana" and not shared[0]["mine"]
    assert client.get(f"/api/designer/layouts/{layout['id']}").status_code == 200
    assert client.put(f"/api/designer/layouts/{layout['id']}", json={"name": "Mine now"}).status_code == 403
    assert client.request("DELETE", f"/api/designer/layouts/{layout['id']}", json={}).status_code == 403

    sign_in(client, "quinn")                                            # the Designer right is needed
    assert client.get("/api/designer/layouts").status_code == 403

    sign_in(client, "dana")
    assert client.request("DELETE", f"/api/designer/layouts/{layout['id']}", json={}).json() == {"deleted": layout["id"]}
    assert client.get("/api/designer/layouts").json()["mine"] == []


def test_checks(client):
    make_user(client, "dana", ["designer"])
    sign_in(client, "dana")
    assert client.post("/api/designer/layouts", json={"name": "", "design": DESIGN}).status_code == 422
    assert client.post("/api/designer/layouts", json={"name": "x" * 81, "design": DESIGN}).status_code == 422
    assert client.post("/api/designer/layouts", json={"name": "No design"}).status_code == 422
    assert client.post("/api/designer/layouts", json={"name": "Bad", "design": {"bands": []}}).status_code == 422
    big = {**DESIGN, "bands": {"title": {"height": 10, "elements": [{"type": "image", "src": "data:image/png;base64," + "A" * (3 * 1024 * 1024)}]}}}
    assert client.post("/api/designer/layouts", json={"name": "Huge", "design": big}).status_code == 413
    assert client.get("/api/designer/layouts/../../etc").status_code == 404
    assert client.get("/api/designer/layouts/ly_nothere00000").status_code == 404
