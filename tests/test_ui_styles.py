"""Page styles (Unikrew, PixelFX, Studio, Bold): each user's own choice on the server, and the admin's default for everyone else."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_access_rights import ADMIN_HEADERS, make_user, sign_in  # noqa: E402
from test_workspace_and_server import client  # noqa: E402,F401


def _fresh_default():
    from backend.app import ui_style  # noqa: PLC0415
    ui_style._CACHE.update(at=0.0, value=None)


def test_default_style_is_public_and_set_by_an_admin(client):
    _fresh_default()
    assert client.get("/api/branding").json()["style"] == "unikrew"          # the sign-in page needs it too
    assert client.put("/api/admin/ui-style", json={"style": "bold"}).status_code in (401, 403)
    make_user(client, "dina", ["designer"])
    sign_in(client, "dina")
    assert client.put("/api/admin/ui-style", json={"style": "bold"}).status_code == 403
    make_user(client, "adam", ["admin"])                                       # an admin, not only a super admin
    sign_in(client, "adam")
    assert client.put("/api/admin/ui-style", json={"style": "neon"}).status_code == 422
    saved = client.put("/api/admin/ui-style", json={"style": "studio"})
    assert saved.status_code == 200 and saved.json()["style"] == "studio"
    assert client.get("/api/branding").json()["style"] == "studio"
    assert client.get("/api/server/me").json()["defaultStyle"] == "studio"


def test_each_user_keeps_their_own_style_across_sign_ins(client):
    _fresh_default()
    make_user(client, "sara", ["server"])
    make_user(client, "ali", ["server"])
    sign_in(client, "sara")
    assert client.get("/api/server/me").json()["style"] is None               # nothing chosen: the default applies
    assert client.put("/api/server/me/style", json={"style": "neon"}).status_code == 422
    assert client.put("/api/server/me/style", json={"style": "bold"}).json()["style"] == "bold"
    sign_in(client, "ali")
    assert client.get("/api/server/me").json()["style"] is None               # one user's choice is theirs only
    sign_in(client, "sara")                                                    # a fresh sign-in keeps it
    assert client.get("/api/server/me").json()["style"] == "bold"
    assert client.put("/api/server/me/style", json={"style": ""}).json()["style"] is None   # back to the default
    assert client.get("/api/server/me").json()["style"] is None
    client.post("/api/server/logout", json={})
    assert client.put("/api/server/me/style", json={"style": "bold"}).status_code == 401


def test_deleting_a_user_removes_their_style(client):
    from backend.app.db import entities as ent  # noqa: PLC0415
    make_user(client, "temp", ["server"])
    sign_in(client, "temp")
    client.put("/api/server/me/style", json={"style": "studio"})
    assert any(row["settingName"] == "style" for row in ent.get_entities().find(ent.USER_SETTINGS))
    client.post("/api/server/logout", json={})
    client.cookies.clear()
    assert client.delete("/api/admin/users/temp", headers=ADMIN_HEADERS).status_code == 200
    assert not ent.get_entities().find(ent.USER_SETTINGS)


@pytest.mark.parametrize("page", ["admin", "analytics", "embed", "home", "index", "query", "server"])
def test_the_theme_is_read_before_the_page_is_drawn(page):
    """theme.js stays an ordinary script in <head>, before the page's own module: as a module it would run after the first
    paint and the page would flash in the wrong colours."""
    root = Path(__file__).resolve().parent.parent
    for place in (root / "frontend" / f"{page}.html", next((root / "ui" / "app").rglob(f"{page}.html"))):
        html = place.read_text(encoding="utf-8")
        head = html[:html.index("</head>")]
        theme = re.search(r"<script\b([^>]*)\bsrc=\"/assets/brand/theme\.js\"([^>]*)>", head)
        assert theme, place
        assert not re.search(r"module|defer|async", theme[1] + theme[2]), place
        module = re.search(r"<script\b[^>]*type=\"module\"", html)
        assert module and theme.start() < module.start(), place
