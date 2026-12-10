"""Release check: the version tag, the code and the Kubernetes image all say the same version.

    python tools/release_version.py                  the version in the code (and that every file agrees)
    python tools/release_version.py refs/tags/v0.4.0  also that the tag is that version

To release 0.4.0: change SERVICE_VERSION (backend/app/constants.py), the version in pyproject.toml, the version badge in
README.md and newTag in deploy/kubernetes/kustomization.yaml, merge, then push the tag v0.4.0.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLACES = {
    "backend/app/constants.py": r'SERVICE_VERSION = "([^"]+)"',
    "pyproject.toml": r'(?m)^version = "([^"]+)"',
    "README.md": r"badge/version-([0-9][^-]*)-",
    "deploy/kubernetes/kustomization.yaml": r'newTag: "?([0-9][^"\s]*)',
}


def versions() -> dict[str, str]:
    found = {}
    for name, pattern in PLACES.items():
        match = re.search(pattern, (ROOT / name).read_text(encoding="utf-8"))
        found[name] = match.group(1) if match else "not found"
    return found


def problem(ref: str = "") -> str:
    """"" when all is well, else what is wrong."""
    found = versions()
    if len(set(found.values())) != 1:
        return "The files do not agree on the version: " + ", ".join(f"{name} {value}" for name, value in found.items())
    version = next(iter(found.values()))
    if ref.startswith("refs/tags/") and ref != f"refs/tags/v{version}":
        return f"The tag is {ref.removeprefix('refs/tags/')} but the code is version {version}"
    return ""


if __name__ == "__main__":
    wrong = problem(sys.argv[1] if len(sys.argv) > 1 else "")
    print(wrong or f"version {next(iter(versions().values()))}")
    raise SystemExit(1 if wrong else 0)
