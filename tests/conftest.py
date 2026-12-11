"""Every test runs on throwaway storage, never on the developer's real settings.

The project's .env (a developer's real storage database, secrets key, tokens) is not read during tests, and
storage settings inherited from the shell are removed. A test that needs a database sets it itself
(tests/test_system_db.py uses MONGO_TEST_URL, PG_TEST_URL, … which point at test servers only)."""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ["REPORTING_SKIP_ENV_FILE"] = "1"
for _name in ("REPORTING_STORAGE", "REPORTING_STORAGE_URL", "REPORTING_SECRETS_KEY", "REPORTING_DATA_DIR",
              "REPORTING_ORG_ID", "REPORTING_ENABLED_AREAS", "REPORTING_ACCESS_SECRET", "REPORTING_DESIGNER_TOKEN"):
    os.environ.pop(_name, None)

# A test that names no data folder of its own gets a temporary one: this project's data/ may belong to a running server
# (its request log, records, adapters), and its adapters must not be copied into the tests either.
_ROOT = Path(tempfile.mkdtemp(prefix="reporting-tests-")).resolve()
atexit.register(shutil.rmtree, _ROOT, ignore_errors=True)
os.environ["REPORTING_DATA_DIR"] = str(_ROOT / "data")
os.environ["REPORTING_TRAFFIC_GUARD"] = "off"      # hundreds of calls a second from one address; test_traffic.py switches it on
os.environ["REPORTING_API_BURST_PER_SECOND"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend.app.storage import files as _files  # noqa: E402

_files.PROJECT_ROOT = _ROOT


# ---------------------------------------------------------------- a reliable signal: groups, a time limit, no silent skips
import faulthandler  # noqa: E402
import threading  # noqa: E402

import pytest  # noqa: E402

# Tests that talk to a real database server (MongoDB, PostgreSQL, MySQL, SQL Server, Oracle, Redis) through *_TEST_URL.
# They are the "integration" group; everything else is the "unit" group and needs no service (docs/TESTING.md).
INTEGRATION_MODULES = {"test_migration_recovery", "test_query_views", "test_query_workspace", "test_sql_dialects",
                       "test_sql_reports", "test_storage", "test_redis_server", "test_system_db", "test_regression_upgrade"}

# The longest one test may take (seconds) before every thread's stack is printed and the run stops: a test that
# hangs shows where it hangs instead of stalling the run until CI gives up. 0 = no limit.
TEST_TIMEOUT = float(os.getenv("REPORTING_TEST_TIMEOUT", "300") or 0)

# Comma-separated services that must really be tested, e.g. "MONGO,PG,MYSQL": a test skipped because its
# <NAME>_TEST_URL is missing then fails instead (CI sets this, so a service that did not start cannot pass quietly).
REQUIRED_DBS = [name.strip().upper() for name in os.getenv("REPORTING_REQUIRE_TEST_DBS", "").split(",") if name.strip()]


_CONFIG: list = []


def pytest_configure(config):
    _CONFIG[:] = [config]
    config.addinivalue_line("markers", "integration: needs a real database server (a *_TEST_URL)")


def pytest_collection_modifyitems(config, items):
    for item in items:
        if item.module.__name__.rsplit(".", 1)[-1] in INTEGRATION_MODULES:
            item.add_marker(pytest.mark.integration)


def _stop_hung_test(nodeid: str) -> None:
    """Called when one test ran past the limit: name it, print where every thread is, and stop the run."""
    capture = _CONFIG[0].pluginmanager.getplugin("capturemanager") if _CONFIG else None
    if capture is not None:
        try:
            capture.suspend_global_capture(in_=True)      # print on the real terminal / CI log, not into pytest's capture
        except Exception:  # noqa: BLE001 - printing the stacks matters more
            pass
    sys.stderr.write(f"\n\n=== {nodeid} ran longer than {TEST_TIMEOUT:g} s (REPORTING_TEST_TIMEOUT): stacks of every thread ===\n")
    faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
    sys.stderr.write(f"=== stopped: {nodeid} hung ===\n")
    sys.stderr.flush()
    os._exit(3)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    timer = None
    if TEST_TIMEOUT > 0:
        timer = threading.Timer(TEST_TIMEOUT, _stop_hung_test, args=(item.nodeid,))
        timer.daemon = True
        timer.start()
    try:
        yield
    finally:
        if timer is not None:
            timer.cancel()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if not REQUIRED_DBS or not report.skipped:
        return
    reason = str(report.longrepr[2] if isinstance(report.longrepr, tuple) else report.longrepr)
    missing = [name for name in REQUIRED_DBS if f"{name}_TEST_URL" in reason]
    if missing:
        report.outcome = "failed"
        report.longrepr = (f"{item.nodeid} was skipped for want of {', '.join(f'{n}_TEST_URL' for n in missing)}, "
                           "but REPORTING_REQUIRE_TEST_DBS says that service must be tested")
