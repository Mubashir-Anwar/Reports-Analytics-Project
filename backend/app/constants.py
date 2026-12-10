"""Fixed values shared by the whole service (patterns, roles, formats, cookie names)."""
from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]  # the repository root (ui/, data/, reports/, .env)

# Areas that can be switched off per deployment (REPORTING_ENABLED_AREAS). /reports, /generate and /health are always on.
ALL_AREAS = ("runner", "admin", "designer", "server", "analytics", "docs")
ROLE_TOKEN_MIN_LENGTH = 24
# /server login: users live in <data dir>/users.json (PBKDF2 hashes), sessions are signed cookies.
USER_ROLES = ("viewer", "designer", "admin")  # lowest to highest (derived from the rights below; used by folder permissions)
# What a user may open. A super admin has every right and is the only one who may manage administrators.
USER_RIGHTS = ("admin", "designer", "query", "views", "edit", "ai", "server", "analytics", "python", "pipelines", "runner")
RIGHT_LABELS = {"admin": "Admin", "designer": "Designer", "query": "Query", "server": "Report Server", "analytics": "Analytics", "python": "Python scripts", "pipelines": "Pipelines (ETL)", "runner": "Run reports by URL", "views": "Create views", "edit": "Edit data", "ai": "Ask AI"}
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{1,63}$")
MIN_PASSWORD_LENGTH = 8
PASSWORD_ITERATIONS = 600_000  # PBKDF2-SHA256, OWASP 2023
LEGACY_PASSWORD_ITERATIONS = 240_000  # accounts saved before; upgraded at their next sign-in
SESSION_COOKIE = "rs_session"
BOOTSTRAP_USERNAME = "admin"
WORKSPACE_META = "_workspace"  # designer-only bookkeeping inside a workspace draft; never published

SERVICE_VERSION = "0.3.0"
OUTPUT_FORMATS = {"csv", "xlsx", "pdf"}
QUERY_LANGUAGES = {"aggregation-json", "mongosh", "javascript", "python", "sql", "none"}  # none = no data (static page)
# Data adapter kinds: MongoDB, and SQL databases through backend/app/connectors/sql.py
ADAPTER_TYPES = {"mongodb", "postgresql", "mysql", "sqlserver", "oracle", "mariadb", "snowflake", "clickhouse", "elasticsearch",
                 "redis", "sqlite", "duckdb", "files", "gsheets", "webapi"}
METADATA_KEYS = {"GeneratedBy", "GeneratedByCode", "Folder", "Generate"}
# Signed /generate links carry these two query parameters; they are never report parameters.
SIGNED_LINK_KEYS = ("Expires", "Signature", "KeyId")
MIN_ACCESS_SECRET_LENGTH = 32
# Any of these means the request passed through a proxy, so "loopback client" proves nothing.
BOOTSTRAP_PROXY_HEADERS = ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip", "via")
REPORT_PATH = re.compile(r"^([A-Za-z0-9_-]+)\.(csv|xlsx|pdf)$", re.IGNORECASE)
COLLECTION_TEMPLATE = re.compile(r"^(?:[A-Za-z0-9_.\-]|\$P\{[A-Za-z_][A-Za-z0-9_]*\}){1,160}$")
COLLECTION_PARAM_VALUE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
REPORT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
CONNECTION_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
ENV_KEY_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")

# The product name shown on pages and in the Postman environment (frontend: src/shared/brand.js).
BRAND_NAME = "Analysis"             # the default; Admin → Branding renames it (backend/app/branding.py)
BRAND_TAGLINE = "Design · Publish · Deliver"

# The Analytics model as a data source of reports and the Query workspace (analytics/report_source.py): a fixed id,
# not a stored data adapter. Kept here so the rest of the service need not import the optional Analytics part.
ANALYTICS_MODEL_ID = "analytics-model"
ANALYTICS_MODEL_KIND = "analytics"
ANALYTICS_MODEL_URL = "analytics://model"
