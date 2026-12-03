"""Run one group of backend tests the way CI does, and leave a clear record of it.

    python tools/ci_pytest.py <name> [pytest arguments…]
    python tools/ci_pytest.py unit -m "not integration"
    python tools/ci_pytest.py integration -m integration

Writes test-reports/<name>.log (the whole output) and test-reports/<name>.xml (JUnit). It also prints the 25
slowest tests. On GitHub Actions every failure becomes an annotation, and the step summary shows the result, the
time taken and the slowest tests. The exit code is pytest's, so a failure, a hung test (see REPORTING_TEST_TIMEOUT
in tests/conftest.py) or a missing required database (REPORTING_REQUIRE_TEST_DBS) fails the step.
See docs/TESTING.md.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "test-reports"


def main(argv: list[str]) -> int:
    if not argv or argv[0].startswith("-"):
        print(__doc__)
        return 2
    name, extra = argv[0], argv[1:]
    REPORTS.mkdir(exist_ok=True)
    log_path = REPORTS / f"{name}.log"
    command = [sys.executable, "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider", "--durations=25",
               f"--junitxml={REPORTS / f'{name}.xml'}", *extra]
    print("$", " ".join(command[1:]), flush=True)
    started = time.monotonic()
    lines: list[str] = []
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding="utf-8", errors="replace")
        assert process.stdout is not None
        for line in process.stdout:
            sys.stdout.write(line)
            log.write(line)
            lines.append(line.rstrip("\n"))
        status = process.wait()
    seconds = time.monotonic() - started
    _report(name, status, seconds, lines)
    return status


def _report(name: str, status: int, seconds: float, lines: list[str]) -> None:
    result = next((line.strip("= ") for line in reversed(lines) if re.search(r"\b(passed|failed|error|no tests ran)\b", line)), "")
    hung = next((line for line in lines if "ran longer than" in line), "")
    if hung:
        result = hung.strip("= ")
    failures = [line for line in lines if re.match(r"^(FAILED|ERROR) ", line)]
    slowest = _slowest(lines)
    print(f"\n[{name}] exit {status} in {seconds:.0f} s: {result or 'no result line (the run stopped early)'}")
    if os.getenv("GITHUB_ACTIONS") == "true":
        for line in failures[:30]:
            print(f"::error title=pytest {name}::{line}")
        if hung:
            print(f"::error title=pytest {name}::{hung.strip('= ')}")
        summary = os.getenv("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as out:
                mark = "✅" if status == 0 else "❌"
                out.write(f"### {mark} Backend tests: {name}\n\n{result or 'stopped early'} — {seconds:.0f} s (exit {status})\n\n")
                if failures:
                    out.write("**Failures**\n\n" + "\n".join(f"- `{line}`" for line in failures[:30]) + "\n\n")
                if slowest:
                    out.write("<details><summary>Slowest tests</summary>\n\n| seconds | phase | test |\n|---:|---|---|\n")
                    out.write("\n".join(f"| {s} | {phase} | `{test}` |" for s, phase, test in slowest) + "\n\n</details>\n\n")


def _slowest(lines: list[str]) -> list[tuple[str, str, str]]:
    found = []
    for line in lines:
        match = re.match(r"^\s*([\d.]+)s (call|setup|teardown)\s+(\S+)", line)
        if match:
            found.append(match.groups())
    return found[:25]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
