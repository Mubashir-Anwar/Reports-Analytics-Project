"""Data adapters are private to whoever connected them.

* the creator sees and changes their own; another person with the same part's right does not see it;
* on first connect the creator may tick more parts (only those they have the right for): a copy is made in each;
* an administrator sees all and may share one with everyone (then others use it, but only the owner changes it);
* adapters from before owners (no owner) stay as they were: everyone with the part's right sees them.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_access_rights import ADMIN_HEADERS, make_user, sign_in  # noqa: E402
from test_workspace_and_server import client  # noqa: E402,F401

URI = "mongodb://127.0.0.1:1/sales"


def _ids(client, area="query"):  # noqa: F811
    return {item["id"]: item for item in client.get(f"/api/data-sources?area={area}").json()["connections"]}


def test_private_to_the_owner_until_shared(client):  # noqa: F811
    make_user(client, "ali", ["query", "designer"])
    make_user(client, "sara", ["query"])
    sign_in(client, "ali")
    saved = client.post("/api/data-sources", json={"name": "Ali sales", "uri": URI, "area": "query", "create": True})
    assert saved.status_code == 200 and saved.json()["connection"]["owner"] == "ali"
    mine = _ids(client)["ali_sales"]
    assert mine["mine"] is True and mine["canChange"] is True and mine["shared"] is False
    sign_in(client, "sara")
    assert "ali_sales" not in _ids(client)
    assert client.post("/api/data-sources/ali_sales/test", json={}).status_code == 404
    assert client.request("DELETE", "/api/data-sources/ali_sales", json={}).status_code == 404
    # sara cannot take the name over by saving the same id
    assert client.post("/api/data-sources", json={"id": "ali_sales", "name": "Mine now", "uri": URI, "area": "query"}).status_code == 404
    # an administrator shares it: sara sees and uses it, but may not change it
    assert client.get("/api/data-sources?area=query", headers=ADMIN_HEADERS).status_code == 200
    assert client.put("/api/data-sources/ali_sales/share", json={"shared": True}).status_code == 403
    client.cookies.clear()
    shared = client.put("/api/data-sources/ali_sales/share", headers=ADMIN_HEADERS, json={"shared": True})
    assert shared.json() == {"connectionId": "ali_sales", "shared": True}
    sign_in(client, "sara")
    seen = _ids(client)["ali_sales"]
    assert seen["shared"] is True and seen["mine"] is False and seen["canChange"] is False
    assert client.request("DELETE", "/api/data-sources/ali_sales", json={}).status_code == 403
    sign_in(client, "ali")
    assert client.post("/api/data-sources", json={"id": "ali_sales", "name": "Ali sales 2", "uri": URI, "area": "query"}).status_code == 200
    assert _ids(client)["ali_sales"]["shared"] is True                # an edit keeps the sharing


def test_first_connect_adds_the_ticked_parts_the_user_may_use(client):  # noqa: F811
    make_user(client, "ali", ["query", "designer"])
    sign_in(client, "ali")
    saved = client.post("/api/data-sources", json={"name": "Orders", "uri": URI, "area": "query", "create": True,
                                                   "parts": ["designer", "server", "query"]}).json()
    assert set(saved["alsoIn"]) == {"designer"}                       # no Server right: not made there
    designer = _ids(client, "designer")
    copy = designer[saved["alsoIn"]["designer"]]
    assert copy["mine"] is True and copy["name"] == "Orders"


def test_adapters_without_owner_stay_visible(client):  # noqa: F811
    client.post("/api/data-sources", headers=ADMIN_HEADERS, json={"name": "Old one", "uri": URI, "area": "query", "create": True})
    make_user(client, "sara", ["query"])
    sign_in(client, "sara")
    assert "old_one" in _ids(client)
