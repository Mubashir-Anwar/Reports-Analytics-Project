"""The service for the browser tests: a throwaway data folder and a made-up data source, nothing real.

    python frontend/tests/browser/serve.py <port>

Started by frontend/tests/browser/harness.mjs with REPORTING_DATA_DIR (a new temporary folder) and
REPORTING_ADMIN_TOKEN (random for each run). The project's .env is never read. The data source "default" answers
every query with the same 40 rows, so reports, previews and runs work without a database.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
os.environ["REPORTING_SKIP_ENV_FILE"] = "1"
for name in ("REPORTING_STORAGE", "REPORTING_STORAGE_URL", "REPORTING_SECRETS_KEY", "REPORTING_ENABLED_AREAS",
             "REPORTING_DESIGNER_TOKEN", "REPORTING_ADMIN_ALLOWED_IPS", "SMTP_HOST"):
    os.environ.pop(name, None)
os.environ.setdefault("REPORTING_LOG_TO_FILE", "false")
data = Path(os.environ.get("REPORTING_DATA_DIR", ""))
# only the folder the harness made (rs-browser-…): never a real data folder
if not os.environ.get("REPORTING_ADMIN_TOKEN") or not data.is_dir() or not data.name.startswith("rs-browser-"):
    sys.exit("serve.py needs REPORTING_DATA_DIR (a temporary rs-browser-… folder made by harness.mjs) and REPORTING_ADMIN_TOKEN")
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

(data / "connections.json").write_text(json.dumps({"connections": [
    {"id": "default", "name": "Sample data", "storage": "file", "database": "sample"}]}), encoding="utf-8")
(data / "private_secrets.json").write_text(json.dumps({"admin_token": os.environ["REPORTING_ADMIN_TOKEN"], "mongo_connections": {
    "default": {"uri": "mongodb://sample.invalid/sample", "database": "sample"}}}), encoding="utf-8")

from backend.app.connectors import mongodb  # noqa: E402

ROWS = [{"Name": f"Customer {n:02d}", "City": ["Lahore", "Karachi", "Islamabad", "Dubai"][n % 4], "Amount": 100 + 25 * n,
         "Day": datetime(2026, 1, 1) + timedelta(days=n)} for n in range(40)]


class _Admin:
    def command(self, *_a, **_k):
        return {"ok": 1}


class _Database(dict):
    def list_collection_names(self, *_a, **_k):
        return ["orders"]


class FakeMongoClient:
    """Stands in for pymongo.MongoClient: one database with one collection, "orders"."""

    def __init__(self, *_a, **_k):
        self.admin = _Admin()

    def __getitem__(self, _name):
        return _Database(orders=object())

    def close(self):
        pass


mongodb.MongoClient = FakeMongoClient
mongodb._execute_report_pipeline = lambda *_a, **_k: [dict(row) for row in ROWS]

from backend.app.main import app  # noqa: E402

app.state.ctx.iter_report_rows = lambda *_a, limit=None, **_k: iter([dict(row) for row in ROWS][: limit or None])

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
