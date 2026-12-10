"""The release and licence files agree with the code: the version in its four places, every package in the licence list,
a time limit on every CI job, and the "Source code" link the AGPL asks for."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from backend.app import branding

ROOT = Path(__file__).resolve().parents[1]


def run(tool: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(ROOT / "tools" / tool), *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def test_the_version_is_the_same_everywhere():
    done = run("release_version.py")
    assert done.returncode == 0, done.stdout + done.stderr


def test_a_tag_of_another_version_is_refused():
    assert run("release_version.py", "refs/tags/v99.0.0").returncode != 0


def test_every_package_is_in_the_licence_list():
    done = run("third_party_licenses.py", "--check")
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize("name", ["ci.yml", "release.yml", "dependencies.yml"])
def test_no_job_can_hang_for_hours(name):
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))["jobs"]
    assert [key for key, job in jobs.items() if "timeout-minutes" not in job and "uses" not in job] == []


def test_the_image_is_published_only_for_a_tag_after_every_check():
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))["jobs"]
    publish = jobs["publish"]
    assert set(publish["needs"]) >= set(jobs) - {"publish"}
    assert "refs/tags/v" in publish["if"]
    assert [key for key, job in jobs.items() if "packages" in (job.get("permissions") or {})] == ["publish"]


@pytest.mark.parametrize("value, link", [("", branding.SOURCE_URL), ("https://example.com/mine", "https://example.com/mine"),
                                         ("javascript:alert(1)", branding.SOURCE_URL), ("off", "")])
def test_the_source_code_link(monkeypatch, value, link):
    monkeypatch.setenv("REPORTING_SOURCE_URL", value)
    assert branding.source_url() == link
