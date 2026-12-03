"""Scan your own servers for open ports and known vulnerabilities with Flan Scan (Cloudflare's open-source scanner:
nmap with the vulners script, which matches the versions it finds against the CVE database).

    python tools/flan_scan.py --i-own-these-hosts 203.0.113.10 reports.example.com
    python tools/flan_scan.py --i-own-these-hosts --format html 10.0.0.0/28

Needs git and Docker on the machine that runs it (a deploy or CI machine; the scan does not need this project's
Python packages). The first run clones https://github.com/cloudflare/flan into .flan/ (git ignores it) and builds
its image; later runs reuse both (--update fetches the newest Flan again). The report goes to security-results/
(also ignored by git): markdown by default, or --format html / json / tex.

Scan only machines you own or have written permission to test. A scan from outside (another network) shows what
the internet sees; a scan from inside shows more. Behind Cloudflare, scan the origin's own address too: Cloudflare
hides it from visitors, but the scan should confirm that only the tunnel or Cloudflare can reach it.
"""
from __future__ import annotations

import argparse
import ipaddress
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FLAN_REPO = "https://github.com/cloudflare/flan.git"
IMAGE = "flan_scan"
HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")


def valid_target(value: str) -> str:
    """An IP address, a network (at most 1024 addresses) or a host name; nothing that could be read as an option."""
    try:
        network = ipaddress.ip_network(value, strict=False)
    except ValueError:
        if HOST_RE.fullmatch(value):
            return value
        raise argparse.ArgumentTypeError(f"{value!r} is not an IP address, network or host name") from None
    if network.num_addresses > 1024:
        raise argparse.ArgumentTypeError(f"{value} has {network.num_addresses} addresses; scan at most 1024 at a time")
    return str(network) if network.num_addresses > 1 else str(network.network_address)


def run(command: list[str], **kwargs) -> None:
    print("$", " ".join(command), flush=True)
    subprocess.run(command, check=True, **kwargs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("targets", nargs="+", type=valid_target, help="IP addresses, networks or host names")
    parser.add_argument("--i-own-these-hosts", action="store_true", dest="owned",
                        help="confirms you own the targets or have written permission to scan them")
    parser.add_argument("--format", choices=["md", "html", "json", "tex"], default="md")
    parser.add_argument("--flan-dir", default=str(ROOT / ".flan"))
    parser.add_argument("--out", default=str(ROOT / "security-results"))
    parser.add_argument("--update", action="store_true", help="fetch the newest Flan and build its image again")
    args = parser.parse_args(argv)
    if not args.owned:
        parser.error("add --i-own-these-hosts: scan only machines you own or may test")
    missing = [tool for tool in ("git", "docker") if shutil.which(tool) is None]
    if missing:
        parser.error(f"needs {' and '.join(missing)} on this machine")

    flan, out = Path(args.flan_dir), Path(args.out)
    if not (flan / ".git").exists():
        run(["git", "clone", "--depth", "1", FLAN_REPO, str(flan)])
        args.update = True
    elif args.update:
        run(["git", "-C", str(flan), "pull", "--ff-only"])
    if args.update or subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode != 0:
        run(["docker", "build", "-t", IMAGE, str(flan)])

    shared = flan / "shared"
    (shared / "reports").mkdir(parents=True, exist_ok=True)
    (shared / "xml_files").mkdir(parents=True, exist_ok=True)
    (shared / "ips.txt").write_text("\n".join(args.targets) + "\n", encoding="utf-8")
    before = set((shared / "reports").iterdir())
    run(["docker", "run", "--rm", "-v", f"{shared.resolve()}:/shared", "-e", f"format={args.format}", IMAGE])
    reports = sorted(set((shared / "reports").iterdir()) - before, key=lambda path: path.stat().st_mtime)
    if not reports:
        print("Flan wrote no report; see its output above", file=sys.stderr)
        return 1
    out.mkdir(parents=True, exist_ok=True)
    for report in reports:
        shutil.copy2(report, out / report.name)
        print(f"Report: {out / report.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
