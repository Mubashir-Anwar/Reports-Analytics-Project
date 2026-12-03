"""Round 12 security: /admin is invisible to strangers, and the session cookie is Secure behind an HTTPS proxy."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from test_access_rights import make_user, sign_in  # noqa: E402
from test_workspace_and_server import client, setup_login  # noqa: E402,F401


def test_admin_page_looks_like_a_missing_page_to_strangers(client):
    client.cookies.clear()
    for path in ("/admin", "/admin/", "/admin?next=/x", "/admin#keys"):
        hidden, missing = client.get(path, follow_redirects=False), client.get("/nothing-here", follow_redirects=False)
        assert hidden.status_code == 404 and hidden.content == missing.content and "location" not in hidden.headers
    assert client.get("/api/admin/users").status_code == 401                     # the API gives no data either


def test_admin_page_opens_after_sign_in_and_others_see_no_access(client):
    make_user(client, "rana", ["runner"])
    sign_in(client, "rana")
    assert client.get("/admin").status_code == 403                                # a colleague: "No access", as before
    client.cookies.clear()
    assert setup_login(client).status_code == 200
    assert client.get("/admin").status_code == 200


def test_session_cookie_is_secure_behind_a_trusted_https_proxy(client, monkeypatch):
    app = client.app
    monkeypatch.setenv("REPORTING_TRUSTED_PROXIES", "10.0.0.0/8")
    monkeypatch.delenv("REPORTING_SECURE_COOKIES", raising=False)
    behind = TestClient(app, client=("10.1.2.3", 50000), headers={"X-Forwarded-Proto": "https"})
    answer = setup_login(behind)
    assert answer.status_code == 200 and "secure" in answer.headers["set-cookie"].lower()
    plain = TestClient(app, client=("10.1.2.3", 50000))
    assert "secure" not in setup_login(plain).headers["set-cookie"].lower()
    stranger = TestClient(app, client=("203.0.113.9", 50000), headers={"X-Forwarded-Proto": "https"})
    assert "secure" not in setup_login(stranger).headers["set-cookie"].lower()      # not a trusted proxy: header ignored
