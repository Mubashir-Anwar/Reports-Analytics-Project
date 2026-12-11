"""Docker / compose helper files, and the fallback font for Urdu text."""
import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _make_env():
    spec = importlib.util.spec_from_file_location("make_env", ROOT / "deploy" / "make_env.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_make_env_adds_what_is_missing_and_keeps_what_is_there():
    tool = _make_env()
    text, added = tool.merge("", "https://reports.example.com/")
    assert set(tool.NEEDED) <= set(added) and "REPORTING_PUBLIC_URL=https://reports.example.com\n" in text
    values = re.findall(r"^[A-Z_]+=([0-9a-f]{64})$", text, re.M)
    assert len(values) == len(tool.NEEDED) == len(set(values))
    assert tool.merge(text) == (text, [])                                 # a second run changes nothing
    mine, added = tool.merge("REPORTING_SECRETS_KEY=mine\n")
    assert "REPORTING_SECRETS_KEY=mine" in mine and "REPORTING_SECRETS_KEY" not in added
    with pytest.raises(ValueError, match="empty"):
        tool.merge("STORAGE_DB_PASSWORD=\n")


def test_every_requirement_has_a_tested_version():
    names = {re.split(r"[\[<>=]", line)[0].strip().lower() for line in (ROOT / "requirements.txt").read_text().splitlines() if line.strip()}
    pinned = {line.split("==")[0] for line in (ROOT / "constraints.txt").read_text().splitlines() if "==" in line}
    assert names <= pinned


def test_urdu_without_an_own_font_uses_a_font_of_the_machine(monkeypatch):
    from backend.app import fonts
    monkeypatch.setattr(fonts, "list_fonts", lambda: [])
    monkeypatch.setattr(fonts, "_SYSTEM", {})
    family = fonts.right_to_left_family()
    if family is None:
        pytest.skip("no font with Urdu letters on this machine")
    from reportlab.pdfbase import pdfmetrics
    regular, bold, *_ = fonts.pdf_family(family)
    for name in (regular, bold):
        assert 0x0679 in pdfmetrics.getFont(name).face.charToGlyph


def test_a_font_path_that_is_not_a_font_is_skipped(monkeypatch, tmp_path):
    from backend.app import fonts
    broken = tmp_path / "x.ttf"
    broken.write_bytes(b"no font")
    monkeypatch.setattr(fonts, "list_fonts", lambda: [])
    monkeypatch.setattr(fonts, "_SYSTEM", {})
    monkeypatch.setattr(fonts, "_SYSTEM_FILES", ())
    monkeypatch.setenv("REPORT_RTL_FONT_PATH", str(broken))
    assert fonts.right_to_left_family() is None


@pytest.mark.parametrize("name", ["{Brand}.ttf", "{0}.ttf", "{windows}.ttf", "{.ttf", "}.ttf", "{a.b[c]!r}.ttf"])
def test_a_font_path_may_hold_braces(monkeypatch, tmp_path, name):
    """Only the service's own places are patterns: a set path is a path, whatever letters it holds."""
    from backend.app import fonts
    broken = tmp_path / name
    broken.write_bytes(b"no font")
    monkeypatch.setattr(fonts, "list_fonts", lambda: [])
    monkeypatch.setattr(fonts, "_SYSTEM", {})
    monkeypatch.setattr(fonts, "_SYSTEM_FILES", ())
    for path in (broken, tmp_path / "missing" / name):
        fonts._SYSTEM.clear()
        monkeypatch.setenv("REPORT_RTL_FONT_PATH", str(path))
        assert fonts.right_to_left_family() is None


class UrduFont:
    """Stands in for ReportLab's TTFont: which file was opened, with Urdu letters inside."""
    opened: list = []

    def __init__(self, name, path):
        self.fontName = name
        self.face = type("Face", (), {"charToGlyph": {0x0628: 1, 0x0679: 2, 0x06D2: 3}})()
        UrduFont.opened.append(path)


def _fake_fonts(monkeypatch):
    from reportlab.pdfbase import pdfmetrics, ttfonts

    from backend.app import fonts
    UrduFont.opened = []
    monkeypatch.setattr(ttfonts, "TTFont", UrduFont)
    monkeypatch.setattr(pdfmetrics, "registerFont", lambda font: None)
    monkeypatch.setattr(fonts, "list_fonts", lambda: [])
    monkeypatch.setattr(fonts, "_SYSTEM", {})
    return fonts


def test_the_windows_font_places_are_filled_in(monkeypatch, tmp_path):
    fonts = _fake_fonts(monkeypatch)
    (tmp_path / "Fonts").mkdir()
    for name in ("arial.ttf", "arialbd.ttf"):
        (tmp_path / "Fonts" / name).write_bytes(b"x")
    monkeypatch.delenv("REPORT_RTL_FONT_PATH", raising=False)
    monkeypatch.setenv("WINDIR", str(tmp_path))
    assert fonts.right_to_left_family() == fonts.SYSTEM_RTL
    assert [Path(path).name for path in UrduFont.opened] == ["arial.ttf", "arialbd.ttf"]
    assert all(Path(path).parent == tmp_path / "Fonts" for path in UrduFont.opened)


def test_a_set_font_path_comes_first_even_with_braces(monkeypatch, tmp_path):
    fonts = _fake_fonts(monkeypatch)
    own = tmp_path / "{Brand} Naskh.ttf"
    own.write_bytes(b"x")
    monkeypatch.setenv("REPORT_RTL_FONT_PATH", str(own))
    assert fonts.pdf_family(fonts.SYSTEM_RTL) == ("sys-rtl",) * 4
    assert UrduFont.opened == [str(own)]


def test_no_env_file_is_committed_and_gitignore_covers_it():
    """.env holds the secrets of one installation: never in git (setup makes a new one on every computer)."""
    import shutil
    import subprocess
    root = Path(__file__).resolve().parents[1]
    git = shutil.which("git")
    if not git or not (root / ".git").exists():
        pytest.skip("not a git checkout")
    tracked = subprocess.run([git, "ls-files"], cwd=root, capture_output=True, text=True, check=True).stdout.splitlines()
    assert [name for name in tracked if Path(name).name == ".env" or Path(name).name.startswith(".env.")] == []
    for name in (".env", "deploy/.env", ".env.local"):
        assert subprocess.run([git, "check-ignore", "-q", name], cwd=root, check=False).returncode == 0, name


def test_nginx_needs_no_sticky_sessions_and_follows_new_instances():
    """Tickets, the queue, sessions and rate limits are shared: nginx spreads the load and resolves every web replica."""
    conf = (ROOT / "deploy" / "nginx.conf").read_text(encoding="utf-8")
    assert "least_conn;" in conf and "server web:8000 resolve" in conf and "resolver 127.0.0.11" in conf
    assert not [line for line in conf.splitlines() if line.strip().startswith(("hash ", "ip_hash", "sticky"))]


def test_compose_has_web_and_worker_roles_sharing_the_export_folder():
    text = (ROOT / "deploy" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "REPORTING_ROLE: web" in text and "REPORTING_ROLE: worker" in text
    assert "REPORTING_EXPORT_DIR: /data/exports" in text and "- exports:/data/exports" in text
    assert "replicas: ${WEB_INSTANCES:-2}" in text


def test_compose_runs_python_scripts_in_an_isolated_runner():
    text = (ROOT / "deploy" / "docker-compose.yml").read_text(encoding="utf-8")
    runner = text.split("  python-runner:\n", 1)[1].split("\n  proxy:", 1)[0]
    for line in ("network_mode: none", "read_only: true", 'user: "65534:65534"', 'cap_drop: ["ALL"]',
                 "no-new-privileges:true", "pids_limit:", "mem_limit:", "- pyjobs:/data/pyjobs"):
        assert line in runner, line
    # nothing secret reaches it: no app environment, no system database, no keys
    assert "<<: *app-env" not in runner and "STORAGE_URL" not in runner and "SECRET" not in runner
    assert "REPORTING_PYTHON_RUNNER: service" in text and 'REPORTING_PYTHON_REQUIRE_ISOLATION: "true"' in text
    assert "/data/pyjobs" in (ROOT / "Dockerfile").read_text(encoding="utf-8")
