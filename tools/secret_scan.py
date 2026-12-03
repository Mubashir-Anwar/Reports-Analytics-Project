"""Look for keys, tokens and passwords that must never be in git: in the files git tracks (and new ones it does not
ignore), and with --history in every commit ever made (a key removed later is still in the history, and anyone with the repository can read it).

    python tools/secret_scan.py              # the tracked files as they are now (a second)
    python tools/secret_scan.py --history    # every added line of every commit (CI runs this)
    python tools/secret_scan.py --staged     # what `git commit` would add now (a pre-commit hook)

It prints where each finding is (file, line, commit) with the value hidden, and exits 1 when there is one. What it
looks for: API keys of this product (mrk_…), cloud and AI keys (AWS, Google, GitHub, Slack, Stripe, OpenAI,
Anthropic), private keys with their body, database addresses with a real-looking password, and long random values
given to a name like TOKEN, SECRET, PASSWORD or API_KEY. Examples in docs and tests use made-up values (user:pw@host),
which it leaves alone. A line ending in "# secret-scan: ok" is skipped (only for a value that is not a secret).

Found a real key? Revoke it first (Admin → API keys, or the provider), then remove it; rewriting the history does
not take it back from copies already made.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_PATHS = re.compile(r"^(ui/app/|frontend/package-lock\.json$|docs/pdf/|docs/images/)|\.(png|jpe?g|gif|webp|ico|pdf|parquet|ttf|woff2?|zip)$")
OK_MARK = "secret-scan: ok"
# Made-up values that look random but are not secrets (sha256 of the value, first 16 hex). They are in old commits too,
# so a marker on the line would not do. Add one only after checking the value is not a real key.
NOT_SECRETS = {
    "0e080b6742cbb018",  # .github/workflows/ci.yml: the admin token of the throw-away CI container
    "547480b6be2e2658",  # backend/app/routers/users.py: PASSWORD_ALPHABET, the letters new passwords are made of
    "909d3d54fd7c1ff3",  # tests/test_admin_tools.py: a test password with characters that need encoding
    "c6ad718ab449d6ff",  # tests/test_security.py: the password of a test address that must be hidden
}

KNOWN = [
    ("API key of this product", re.compile(r"\bmrk_[0-9a-f]{12}_[A-Za-z0-9_-]{30,}")),
    ("AWS access key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("GitHub token", re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b|\bgithub_pat_[A-Za-z0-9_]{50,}")),
    ("Slack token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{20,}")),
    ("Stripe key", re.compile(r"\b[rs]k_live_[A-Za-z0-9]{20,}")),
    ("Anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{40,}")),
    ("OpenAI key", re.compile(r"\bsk-(proj-)?[A-Za-z0-9_-]{40,}")),
    ("Private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----\s*[A-Za-z0-9+/=]{40,}")),
]
URL_CREDENTIALS = re.compile(r"\b(?:mongodb(?:\+srv)?|postgres(?:ql)?|mysql|mssql|redis|rediss|amqp|sftp|ftp)://([^:/\s\"'@]+):([^@\s\"']+)@")
ASSIGNMENT = re.compile(r"\b[A-Z0-9_]*(TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|APIKEY|PRIVATE_KEY|ACCESS_KEY)[A-Z0-9_]*\b\s*[:=]\s*[\"']?([^\s\"'#,;]+)")


@dataclass
class Finding:
    kind: str
    where: str
    value: str

    def show(self) -> str:
        hidden = self.value[:4] + "…" if len(self.value) > 6 else "…"
        return f"{self.where}: {self.kind} ({hidden})"


def random_looking(value: str, length: int) -> bool:
    """Long, and made of at least three kinds of character: what a generated secret looks like, unlike a word."""
    if len(value) < length or value.startswith(("${", "{{", "<", "%(")) or "…" in value or "*" * 3 in value:
        return False
    kinds = sum(bool(re.search(pattern, value)) for pattern in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))
    return kinds >= 3 and len(set(value)) >= 10


def fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def scan_line(line: str, where: str) -> list[Finding]:
    if OK_MARK in line:
        return []
    return [finding for finding in _scan_line(line, where) if fingerprint(finding.value) not in NOT_SECRETS]


def _scan_line(line: str, where: str) -> list[Finding]:
    found = [Finding(kind, where, match.group(0)) for kind, pattern in KNOWN for match in pattern.finditer(line)]
    for match in URL_CREDENTIALS.finditer(line):
        if random_looking(match.group(2), 12):
            found.append(Finding("Database address with a password", where, match.group(2)))
    for match in ASSIGNMENT.finditer(line):
        if random_looking(match.group(2), 24):
            found.append(Finding(f"{match.group(1)} value", where, match.group(2)))
    return found


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          check=True).stdout


def scan_files() -> list[Finding]:
    findings: list[Finding] = []
    for name in git("ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0"):   # new files too
        if not name or SKIP_PATHS.search(name):
            continue
        try:
            text = (ROOT / name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            findings += scan_line(line, f"{name}:{number}")
    return findings


def scan_patch(patch: str, label: str) -> list[Finding]:
    """Added lines of a `git log -p` / `git diff` text."""
    findings: list[Finding] = []
    commit, path = label, ""
    for line in patch.splitlines():
        if line.startswith("commit "):
            commit = line.split()[1][:10]
        elif line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("+") and not line.startswith("+++") and path and not SKIP_PATHS.search(path):
            findings += scan_line(line[1:], f"{path} ({commit})")
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--history", action="store_true", help="every commit on every branch")
    group.add_argument("--staged", action="store_true", help="the changes staged for the next commit")
    args = parser.parse_args()
    if args.history:
        findings = scan_patch(git("log", "--all", "-p", "--no-color", "--format=commit %H"), "")
    elif args.staged:
        findings = scan_patch(git("diff", "--cached", "--no-color"), "staged")
    else:
        findings = scan_files()
    unique = {(f.kind, f.where, f.value): f for f in findings}.values()
    for finding in unique:
        print(finding.show())
    print(f"{len(unique)} finding(s)" if unique else "No keys, tokens or passwords found")
    return 1 if unique else 0


if __name__ == "__main__":
    sys.exit(main())
