"""Make THIRD_PARTY_LICENSES.md: the packages the product ships and the licence of each.

    python tools/third_party_licenses.py           writes the file (run it after changing constraints.txt or the web packages)
    python tools/third_party_licenses.py --check   only says whether a package of the lists is missing from the file

Python packages: constraints.txt, with the licence each installed package states. Web packages: frontend/package-lock.json
(the ones that reach the browser; build tools do not ship). Needs the packages installed, nothing else.
"""
from __future__ import annotations

import argparse
import importlib.metadata as metadata
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "THIRD_PARTY_LICENSES.md"
# a package that states no licence in its own data, read by hand from its project page
KNOWN: dict[str, str] = {}
OTHER = [
    ("Noto Naskh Arabic (font, in the Docker image)", "SIL Open Font License 1.1"),
    ("Python, Debian packages (base of the Docker image)", "PSF-2.0 and the licences in /usr/share/doc of the image"),
]


def python_names() -> list[str]:
    lines = (ROOT / "constraints.txt").read_text(encoding="utf-8").splitlines()
    return [line.split("==")[0].strip() for line in lines if "==" in line and not line.startswith("#")]


def python_licence(name: str) -> str:
    try:
        meta = metadata.metadata(name)
    except metadata.PackageNotFoundError:
        return KNOWN.get(name.lower(), "not installed here")
    if meta.get("License-Expression"):
        return meta["License-Expression"]
    classes = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    classes = [c for c in classes if c != "OSI Approved"]
    if classes:
        return ", ".join(classes)
    first = (meta.get("License") or "").strip().splitlines()
    return KNOWN.get(name.lower()) or (first[0][:70] if first else "not stated")


def web_packages() -> list[tuple[str, str, str]]:
    lock = json.loads((ROOT / "frontend" / "package-lock.json").read_text(encoding="utf-8"))
    return sorted((path.removeprefix("node_modules/"), item.get("version", ""), item.get("license", "not stated"))
                  for path, item in lock["packages"].items() if path and not item.get("dev"))


def missing() -> list[str]:
    text = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
    listed = set(re.findall(r"(?m)^\| ([^|]+?) \|", text))
    return [name for name in python_names() + [item[0] for item in web_packages()] if name not in listed]


def build() -> str:
    pins = dict(line.split("==") for line in (ROOT / "constraints.txt").read_text(encoding="utf-8").splitlines()
                if "==" in line and not line.startswith("#"))
    rows = [f"| {name} | {pins[name].strip()} | {python_licence(name)} |" for name in python_names()]
    web = [f"| {name} | {version} | {licence} |" for name, version, licence in web_packages()]
    other = [f"| {name} | {licence} |" for name, licence in OTHER]
    return "\n".join([
        "# Third-party licences", "",
        "Analysis itself is under the GNU AGPL-3.0 ([LICENSE](LICENSE)) or a commercial licence",
        "([COMMERCIAL_LICENSE.md](COMMERCIAL_LICENSE.md)). It is built with the packages below, each under its own licence,",
        "which stays in force. The full text of each is inside the package (`*.dist-info` in the image's `/opt/venv`).", "",
        "Made by `python tools/third_party_licenses.py` from what each package states about itself; it is a list, not legal advice.", "",
        "## Python packages", "", "| Package | Version | Licence |", "|---|---|---|", *rows, "",
        "## Web packages (in the pages the browser loads)", "", "| Package | Version | Licence |", "|---|---|---|", *web, "",
        "## Other", "", "| What | Licence |", "|---|---|", *other, ""])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true")
    if parser.parse_args().check:
        gone = missing()
        print("Run python tools/third_party_licenses.py: not listed: " + ", ".join(gone) if gone else "every package is listed")
        return 1 if gone else 0
    OUT.write_text(build(), encoding="utf-8", newline="\n")
    print(f"{OUT.name}: {len(python_names())} Python and {len(web_packages())} web packages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
