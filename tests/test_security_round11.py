"""Round 11 security: no keys in git (tools/secret_scan.py), the visitor's IP behind Cloudflare, CSP on XML/SVG and on
/docs, the sign-in return address (safeNext), CORS, and the Flan Scan wrapper's guard rails."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.responses import Response
from starlette.requests import Request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT))

from backend.app.security import headers  # noqa: E402
from backend.app.security.access import client_address  # noqa: E402
from test_workspace_and_server import ADMIN, client  # noqa: E402,F401
from tools import flan_scan, secret_scan  # noqa: E402


# ------------------------------------------------------------------ keys in git
def test_no_key_token_or_password_in_the_files():
    assert [finding.show() for finding in secret_scan.scan_files()] == []


@pytest.mark.parametrize("line", [
    "key = 'mrk_0123456789ab_" + "Zx9" * 12 + "'",
    "AWS_ACCESS_KEY_ID=AKIA" + "ABCDEFGHIJKLMNOP",
    "token: ghp_" + "a1B2" * 9,
    "REPORTING_STORAGE_URL=postgresql://reporting:" + "Q7r!x2Lm9#pZ" + "@db.internal:5432/reporting",
    "REPORTING_SESSION_SECRET=" + "kP3$vT8w-Qz1_Lm6Rb4yN0cX",
    "-----BEGIN OPENSSH PRIVATE KEY-----" + "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW",
])
def test_the_scan_finds_real_looking_secrets(line):
    found = secret_scan.scan_line(line, "x.py:1")
    assert found and "…" in found[0].show() and line[-12:] not in found[0].show()      # where, with the value hidden


@pytest.mark.parametrize("line", [
    "mongodb://user:pw@host:27017/reporting", "postgresql://reporting:${STORAGE_DB_PASSWORD}@storage-db:5432/reporting",
    'RUNNER_PASSWORD = "Postman-pass-2026"', "REPORTING_ADMIN_TOKEN=", "placeholder='-----BEGIN OPENSSH PRIVATE KEY----- …'",
    "PASSWORD_ALPHABET = \"ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789\"",
    "SECRET=kP3$vT8w-Qz1_Lm6Rb4yN0cX  # secret-scan: ok",
])
def test_made_up_values_are_left_alone(line):
    assert secret_scan.scan_line(line, "x.py:1") == []


def test_the_history_scan_reads_only_added_lines():
    patch = "\n".join(["commit 0123456789abcdef", "+++ b/app.env", "-SECRET=" + "kP3$vT8w-Qz1_Lm6Rb4yN0cX",
                       "+SECRET=", "+++ b/ui/app/bundle.js", "+x='AKIA" + "ABCDEFGHIJKLMNOP'", "+++ b/.env",
                       "+API_KEY=" + "Zq8-rT2vLp5_Wn9yXc4bMf7$"])
    assert [f.where for f in secret_scan.scan_patch(patch, "")] == [".env (0123456789)"]


def test_ci_scans_the_whole_history():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "python tools/secret_scan.py --history" in ci and "fetch-depth: 0" in ci


# ------------------------------------------------------------------ the visitor's IP behind Cloudflare
def request_from(peer: str, **extra: str) -> Request:
    return Request({"type": "http", "method": "GET", "path": "/", "client": (peer, 1234),
                    "headers": [(name.replace("_", "-").encode(), value.encode()) for name, value in extra.items()]})


def test_cloudflare_header_is_read_only_from_a_trusted_proxy(monkeypatch):
    monkeypatch.setenv("REPORTING_TRUSTED_PROXIES", "172.16.0.0/12")
    monkeypatch.setenv("REPORTING_CLIENT_IP_HEADER", "cf-connecting-ip")
    via_proxy = request_from("172.18.0.5", cf_connecting_ip="198.51.100.7", x_forwarded_for="198.51.100.7, 104.16.0.1")
    assert client_address(via_proxy) == "198.51.100.7"
    assert client_address(request_from("203.0.113.9", cf_connecting_ip="10.0.0.1")) == "203.0.113.9"   # visitor's own header
    assert client_address(request_from("172.18.0.5", cf_connecting_ip="not-an-ip", x_forwarded_for="198.51.100.8")) == "198.51.100.8"
    monkeypatch.delenv("REPORTING_CLIENT_IP_HEADER")
    assert client_address(request_from("172.18.0.5", cf_connecting_ip="198.51.100.7")) == "172.18.0.5"  # off by default


def test_cloudflare_compose_closes_nginx_and_needs_the_token():
    text = (ROOT / "deploy" / "docker-compose.cloudflare.yml").read_text(encoding="utf-8")
    assert "ports: !reset []" in text and "REPORTING_CLIENT_IP_HEADER: cf-connecting-ip" in text
    assert "${CLOUDFLARE_TUNNEL_TOKEN:?" in text and "tunnel --no-autoupdate run" in text


# ------------------------------------------------------------------ CSP, CORS
@pytest.mark.parametrize("kind", ["application/xml; charset=utf-8", "image/svg+xml", "text/xml", "text/html; charset=utf-8"])
def test_answers_a_browser_could_run_scripts_in_get_the_csp(kind):
    response = headers.add_security_headers(request_from("127.0.0.1"), Response(b"<x/>", media_type=kind))
    assert response.headers["Content-Security-Policy"] == headers.CSP


def test_json_needs_no_csp():
    response = headers.add_security_headers(request_from("127.0.0.1"), Response(b"{}", media_type="application/json"))
    assert "Content-Security-Policy" not in response.headers and response.headers["X-Content-Type-Options"] == "nosniff"


def test_docs_allow_only_their_cdn(client):  # noqa: F811
    page = client.get("/docs", headers={"X-Admin-Token": ADMIN})
    assert page.status_code == 200
    policy = page.headers["Content-Security-Policy"]
    assert "https://cdn.jsdelivr.net" in policy and "connect-src 'self'" in policy and "frame-ancestors 'none'" in policy
    assert policy == headers.DOCS_CSP


def test_no_other_site_may_read_the_api(client):  # noqa: F811
    evil = {"Origin": "https://evil.example"}
    preflight = client.options("/api/server/login", headers={**evil, "Access-Control-Request-Method": "POST"})
    me = client.get("/api/server/me", headers=evil)
    for answer in (preflight, me):
        assert not [name for name in answer.headers if name.lower().startswith("access-control-")]


# ------------------------------------------------------------------ sign-in return address
@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_safe_next_keeps_the_user_on_this_site(tmp_path):
    cases = {"/designer?open=X": "/designer?open=X", "/home#a": "/home#a", "//evil.example": "", "/\\evil.example": "",
             "/\t/evil.example": "", "/\n/evil.example": "", "/\r/evil.example": "", "https://evil.example": "",
             "javascript:alert(1)": "", "/ok path": "", "": "", "/%2F%2Fevil.example": "/%2F%2Fevil.example"}
    check = tmp_path / "check.mjs"
    check.write_text(
        "const { safeNext } = await import(process.argv[2]);\n"
        "const cases = JSON.parse(process.argv[3]);\n"
        "console.log(JSON.stringify(Object.keys(cases).map((k) => safeNext(k, 'https://app.example'))));\n", encoding="utf-8")
    module = (ROOT / "frontend" / "src" / "shared" / "safeNext.js").as_uri()   # no React import: runs without node_modules
    out = subprocess.run(["node", str(check), module, json.dumps(cases)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert dict(zip(cases, json.loads(out.stdout))) == cases


# ------------------------------------------------------------------ Flan Scan wrapper
def test_flan_scan_needs_the_ownership_flag_and_plain_targets(capsys):
    with pytest.raises(SystemExit):
        flan_scan.main(["203.0.113.10"])
    assert "--i-own-these-hosts" in capsys.readouterr().err
    for bad in ("-oX/etc/passwd", "10.0.0.0/8", "a b", "host;rm"):
        with pytest.raises(SystemExit):
            flan_scan.main(["--i-own-these-hosts", bad])
    assert flan_scan.valid_target("reports.example.com") == "reports.example.com"
    assert flan_scan.valid_target("203.0.113.0/28") == "203.0.113.0/28"
    assert flan_scan.valid_target("203.0.113.7/32") == "203.0.113.7"


def test_flan_scan_writes_the_targets_and_copies_the_report(tmp_path, monkeypatch):
    flan, out, calls = tmp_path / "flan", tmp_path / "out", []
    (flan / ".git").mkdir(parents=True)
    monkeypatch.setattr(flan_scan.shutil, "which", lambda tool: f"/usr/bin/{tool}")

    def fake_run(command, check=False, **kwargs):
        calls.append(command)
        if command[:2] == ["docker", "run"]:
            (flan / "shared" / "reports" / "report_1.md").write_text("# Flan scan\n", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, b"", b"")
    monkeypatch.setattr(flan_scan.subprocess, "run", fake_run)
    assert flan_scan.main(["--i-own-these-hosts", "--flan-dir", str(flan), "--out", str(out), "203.0.113.10", "reports.example.com"]) == 0
    assert (flan / "shared" / "ips.txt").read_text(encoding="utf-8") == "203.0.113.10\nreports.example.com\n"
    assert (out / "report_1.md").read_text(encoding="utf-8") == "# Flan scan\n"
    docker_run = next(command for command in calls if command[:2] == ["docker", "run"])
    assert "format=md" in docker_run and docker_run[-1] == "flan_scan"
    assert not any(command[:2] == ["git", "clone"] for command in calls)          # the clone is reused
