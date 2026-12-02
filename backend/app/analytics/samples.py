"""Sample dashboards with synthetic demo data (Analytics → Dashboards → Samples).

Every record here is made up by this module (fixed formulas, the same every time): no real customer, branch or sale.
The datasets say so in their description, and their data adapter is a demo one that exists on no server:

    demo-sql       "Demo SQL database (synthetic)"     Orders, Products, Branches, Monthly targets
    demo-mongodb   "Demo MongoDB (synthetic)"          Customers, Support tickets

The data comes with the datasets (Parquet files, as in a .mdash file "with data"), so the samples open on a clean
server without any database. Refreshing a sample dataset is not possible (there is no demo adapter); install the
samples again to restore them.

The demo data lives in Analytics only. The Server does not list the sample dashboards (nor the Samples folder while
only they are in it), the Analytics model of Query / the Designer / report runs does not offer the sample datasets
(report_source.readable), and Home neither counts them nor shows them under Recent.

    Sales overview (demo)            KPIs, monthly trend, category and channel breakdowns, region slicer
    Branches and products (demo)     category comparison, cross-filtering, a detail table, a tile the filters do not reach
    Customers across databases (demo) Orders (SQL) joined with Customers and Support tickets (MongoDB) in one dashboard
    Support desk (demo)              ticket trend, status and priority breakdowns, resolution time, detail table

The model (relationships): Orders.CustomerId → Customers.CustomerId (SQL → MongoDB), Orders.ProductCode →
Products.ProductCode, Orders.BranchCode → Branches.BranchCode, SupportTickets.CustomerId → Customers.CustomerId.
Monthly targets is on purpose related to nothing: a Region or Segment filter says that it does not apply there.
"""
from __future__ import annotations

import secrets
from typing import Any

from backend.app.analytics import importer, settings, store

FOLDER = "Samples"
DEMO_ADAPTERS = {"demo-sql": ("Demo SQL database (synthetic)", "sql"), "demo-mongodb": ("Demo MongoDB (synthetic)", "mongodb")}
NOTE = "Demo data (synthetic): made up by the samples installer, not real records."

# fixed ids, so installing again finds what is already here
IDS = {"orders": "ds_5a0000000001", "products": "ds_5a0000000002", "branches": "ds_5a0000000003",
       "customers": "ds_5a0000000004", "tickets": "ds_5a0000000005", "targets": "ds_5a0000000006"}

# Each dataset: its demo adapter, the query it "would" run, and the DuckDB SQL that makes its synthetic rows.
DATASETS: dict[str, dict[str, Any]] = {
    "branches": {
        "name": "Branches", "adapter": "demo-sql", "query": "SELECT BranchCode, Branch, Region, City FROM branches",
        "sql": """SELECT * FROM (VALUES ('LHR1','Lahore Mall Road','Punjab','Lahore'), ('LHR2','Lahore Gulberg','Punjab','Lahore'),
                  ('KHI1','Karachi Saddar','Sindh','Karachi'), ('KHI2','Karachi Clifton','Sindh','Karachi'),
                  ('ISB1','Islamabad Blue Area','Capital','Islamabad'), ('PEW1','Peshawar University Road','Khyber Pakhtunkhwa','Peshawar'),
                  ('MUL1','Multan Cantt','Punjab','Multan'), ('QTA1','Quetta Jinnah Road','Balochistan','Quetta'))
                  AS t(BranchCode, Branch, Region, City)""",
    },
    "products": {
        "name": "Products", "adapter": "demo-sql", "query": "SELECT ProductCode, Product, Category, UnitPrice FROM products",
        "sql": """SELECT 'P' || lpad(CAST(i AS VARCHAR), 3, '0') AS ProductCode,
                  ['Laptop','Monitor','Keyboard','Mouse','Headset','Printer','Router','Webcam','Tablet','Phone','Charger','Cable'][i % 12 + 1]
                    || ' ' || ['Basic','Plus','Pro'][i // 12 + 1] AS Product,
                  ['Computers','Displays','Accessories','Accessories','Audio','Office','Networking','Accessories','Mobile','Mobile','Accessories','Accessories'][i % 12 + 1] AS Category,
                  CAST(round(([900,250,40,25,80,300,120,60,450,600,20,10][i % 12 + 1]) * (1 + 0.35 * (i // 12)), 2) AS DOUBLE) AS UnitPrice
                  FROM range(36) r(i)""",
    },
    "customers": {
        "name": "Customers", "adapter": "demo-mongodb", "collection": "customers", "query": '[{"$project": {"_id": 0}}]',
        "sql": """SELECT 'C' || lpad(CAST(i AS VARCHAR), 4, '0') AS CustomerId,
                  ['Ayesha','Bilal','Fatima','Hamza','Iqra','Junaid','Kiran','Usman','Sana','Zain'][i % 10 + 1] || ' ' ||
                  ['Khan','Ahmed','Malik','Raza','Qureshi','Siddiqui','Butt','Shah'][(i * 7) % 8 + 1] AS Name,
                  ['Retail','Small business','Enterprise','Government'][(i * 13) % 10 // 3 + 1] AS Segment,
                  ['Bronze','Silver','Gold'][(i * 11) % 3 + 1] AS Tier,
                  ['Lahore','Karachi','Islamabad','Peshawar','Multan','Quetta'][(i * 5) % 6 + 1] AS City,
                  DATE '2023-01-01' + CAST((i * 37) % 900 AS INTEGER) AS JoinedOn
                  FROM range(400) r(i)""",
    },
    "orders": {
        "name": "Orders", "adapter": "demo-sql",
        "query": "SELECT OrderId, OrderDate, CustomerId, ProductCode, BranchCode, Channel, Quantity, Amount FROM orders",
        "sql": """WITH o AS (SELECT i, (i * 2654435761) % 4294967296 AS h FROM range(3600) r(i))
                  SELECT 'O' || lpad(CAST(i AS VARCHAR), 6, '0') AS OrderId,
                  DATE '2025-01-01' + CAST((i * 547) // 3600 + (h % 3) AS INTEGER) AS OrderDate,
                  'C' || lpad(CAST(h % 400 AS VARCHAR), 4, '0') AS CustomerId,
                  'P' || lpad(CAST((h // 400) % 36 AS VARCHAR), 3, '0') AS ProductCode,
                  ['LHR1','LHR2','KHI1','KHI2','ISB1','PEW1','MUL1','QTA1'][(h // 14400) % 8 + 1] AS BranchCode,
                  ['Store','Online','Phone'][(h // 7) % 3 + 1] AS Channel,
                  CAST(1 + (h // 115200) % 4 AS INTEGER) AS Quantity
                  FROM o""",
        # Amount = Quantity × the product's price (with a small discount on some orders): filled in after the products
        "after": """SELECT o.*, CAST(round(o.Quantity * p.UnitPrice * (CASE WHEN o.Channel = 'Online' THEN 0.95 ELSE 1 END), 2) AS DOUBLE) AS Amount
                    FROM read_parquet({orders}) o JOIN read_parquet({products}) p USING (ProductCode) ORDER BY OrderId""",
    },
    "tickets": {
        "name": "Support tickets", "adapter": "demo-mongodb", "collection": "tickets", "query": '[{"$project": {"_id": 0}}]',
        "sql": """WITH t AS (SELECT i, (i * 40503 + 17) % 65536 AS h FROM range(900) r(i))
                  SELECT 'T' || lpad(CAST(i AS VARCHAR), 5, '0') AS TicketId,
                  'C' || lpad(CAST((h * 3) % 400 AS VARCHAR), 4, '0') AS CustomerId,
                  DATE '2025-01-01' + CAST((i * 547) // 900 AS INTEGER) AS OpenedOn,
                  ['Low','Normal','Normal','High','Urgent'][h % 5 + 1] AS Priority,
                  CASE WHEN i > 840 AND h % 3 = 0 THEN 'Open' WHEN h % 11 = 0 THEN 'Waiting' ELSE 'Solved' END AS Status,
                  ['Billing','Delivery','Product','Account'][(h // 5) % 4 + 1] AS Topic,
                  CAST(round(2 + (h % 97) * ([3.0, 1.6, 1.6, 0.8, 0.4][h % 5 + 1]), 1) AS DOUBLE) AS HoursToResolve
                  FROM t""",
    },
    "targets": {
        "name": "Monthly targets", "adapter": "demo-sql", "query": "SELECT Month, Target FROM monthly_targets",
        "sql": """SELECT strftime(DATE '2025-01-01' + INTERVAL (i) MONTH, '%Y-%m') AS Month,
                  CAST(140000 + i * 2500 AS DOUBLE) AS Target FROM range(18) r(i)""",
    },
}

RELATIONSHIPS = [("orders", "CustomerId", "customers", "CustomerId"), ("orders", "ProductCode", "products", "ProductCode"),
                 ("orders", "BranchCode", "branches", "BranchCode"), ("tickets", "CustomerId", "customers", "CustomerId")]


def _f(key: str, column: str, **more: Any) -> dict[str, Any]:
    return {"dataset": IDS[key], "column": column, **more}


def _tile(tile_id: str, kind: str, title: str, at: tuple[int, int, int, int], dataset: str, **query: Any) -> dict[str, Any]:
    x, y, w, h = at
    return {"id": tile_id, "type": kind, "title": title, "x": x, "y": y, "w": w, "h": h, "dataset": IDS[dataset],
            "groupBy": query.get("groupBy", []), "values": query.get("values", []), "filters": query.get("filters", []),
            "sort": query.get("sort", []), "limit": query.get("limit"), "detail": bool(query.get("columns")),
            "columns": query.get("columns", []), "options": query.get("options", {})}


REVENUE = _f("orders", "Amount", agg="sum", label="Revenue")
DASHBOARDS: list[dict[str, Any]] = [
    {"key": "sales", "name": "Sales overview (demo)",
     "description": "Revenue, orders and the average order of 18 months of synthetic sales: the monthly trend and where it comes "
                    "from. Choose a region or a channel to filter every visual. " + NOTE,
     "tiles": [
         _tile("kpi-rev", "kpi", "Revenue", (0, 0, 3, 2), "orders", values=[REVENUE]),
         _tile("kpi-orders", "kpi", "Orders", (3, 0, 3, 2), "orders", values=[_f("orders", "OrderId", agg="countrows", label="Orders")]),
         _tile("kpi-avg", "kpi", "Average order", (6, 0, 3, 2), "orders", values=[_f("orders", "Amount", agg="avg", label="Average order")]),
         _tile("kpi-cust", "kpi", "Customers who bought", (9, 0, 3, 2), "orders", values=[_f("orders", "CustomerId", agg="distinct", label="Customers")]),
         _tile("trend", "line", "Revenue by month", (0, 2, 9, 5), "orders", groupBy=[_f("orders", "OrderDate", bucket="month")], values=[REVENUE]),
         _tile("region", "slicer", "Region", (9, 2, 3, 5), "orders", groupBy=[_f("branches", "Region")]),
         _tile("category", "column", "Revenue by product category", (0, 7, 6, 5), "orders", groupBy=[_f("products", "Category")], values=[REVENUE]),
         _tile("channel", "donut", "Revenue by channel (click to filter)", (6, 7, 6, 5), "orders", groupBy=[_f("orders", "Channel")], values=[REVENUE]),
     ]},
    {"key": "branches", "name": "Branches and products (demo)",
     "description": "Compares the eight demo branches and the product categories. Click a bar to cross-filter the other "
                    "visuals; the targets tile is not related to branches, so it says that the filters do not apply there. " + NOTE,
     "tiles": [
         _tile("by-branch", "bar", "Revenue by branch (click to filter)", (0, 0, 6, 6), "orders", groupBy=[_f("branches", "Branch")], values=[REVENUE]),
         _tile("by-cat", "column", "Units by category", (6, 0, 6, 6), "orders", groupBy=[_f("products", "Category")],
               values=[_f("orders", "Quantity", agg="sum", label="Units")]),
         _tile("category", "slicer", "Category", (0, 6, 3, 6), "orders", groupBy=[_f("products", "Category")]),
         _tile("top-products", "table", "Top products", (3, 6, 9, 6), "orders", groupBy=[_f("products", "Product"), _f("products", "Category")],
               values=[REVENUE, _f("orders", "Quantity", agg="sum", label="Units")], sort=[{"by": "value:0", "dir": "desc"}], limit=15),
         _tile("targets", "column", "Company target by month", (0, 12, 12, 5), "targets", groupBy=[_f("targets", "Month")],
               values=[_f("targets", "Target", agg="sum", label="Target")], sort=[{"by": "group:0", "dir": "asc"}]),
     ]},
    {"key": "customers", "name": "Customers across databases (demo)",
     "description": "Orders come from the demo SQL database, customers and support tickets from the demo MongoDB. The model "
                    "joins them on CustomerId, so a Segment or Tier filter (MongoDB) narrows the revenue (SQL) and the tickets. " + NOTE,
     "tiles": [
         _tile("seg-rev", "column", "Revenue by customer segment (SQL orders × MongoDB customers)", (0, 0, 6, 5), "orders",
               groupBy=[_f("customers", "Segment")], values=[REVENUE]),
         _tile("tier-rev", "pie", "Revenue by tier", (6, 0, 3, 5), "orders", groupBy=[_f("customers", "Tier")], values=[REVENUE]),
         _tile("segment", "slicer", "Segment", (9, 0, 3, 5), "customers", groupBy=[_f("customers", "Segment")]),
         _tile("tickets-seg", "bar", "Tickets by segment (MongoDB × MongoDB)", (0, 5, 6, 5), "tickets",
               groupBy=[_f("customers", "Segment")], values=[_f("tickets", "TicketId", agg="countrows", label="Tickets")]),
         _tile("city", "column", "Revenue by customer city", (6, 5, 6, 5), "orders", groupBy=[_f("customers", "City")], values=[REVENUE]),
         _tile("detail", "table", "Latest orders with their customer", (0, 10, 12, 6), "orders",
               columns=[_f("orders", "OrderId"), _f("orders", "OrderDate"), _f("customers", "Name"), _f("customers", "Segment"),
                        _f("products", "Product"), _f("orders", "Amount")],
               sort=[{"by": "column:1", "dir": "desc"}], limit=100),
     ]},
    {"key": "support", "name": "Support desk (demo)",
     "description": "Synthetic support tickets: how many arrive each month, their status and priority, and how long they "
                    "take to solve. Choose a priority or click a status to filter. " + NOTE,
     "tiles": [
         _tile("kpi-t", "kpi", "Tickets", (0, 0, 3, 2), "tickets", values=[_f("tickets", "TicketId", agg="countrows", label="Tickets")]),
         _tile("kpi-h", "kpi", "Average hours to solve", (3, 0, 3, 2), "tickets", values=[_f("tickets", "HoursToResolve", agg="avg", label="Hours")]),
         _tile("kpi-open", "kpi", "Open now", (6, 0, 3, 2), "tickets", values=[_f("tickets", "TicketId", agg="countrows", label="Open")],
               filters=[{"dataset": IDS["tickets"], "column": "Status", "op": "in", "values": ["Open", "Waiting"]}]),
         _tile("priority", "slicer", "Priority", (9, 0, 3, 7), "tickets", groupBy=[_f("tickets", "Priority")]),
         _tile("trend", "area", "Tickets by month", (0, 2, 9, 5), "tickets", groupBy=[_f("tickets", "OpenedOn", bucket="month")],
               values=[_f("tickets", "TicketId", agg="countrows", label="Tickets")]),
         _tile("status", "donut", "By status (click to filter)", (0, 7, 4, 5), "tickets", groupBy=[_f("tickets", "Status")],
               values=[_f("tickets", "TicketId", agg="countrows", label="Tickets")]),
         _tile("hours", "bar", "Average hours by priority", (4, 7, 4, 5), "tickets", groupBy=[_f("tickets", "Priority")],
               values=[_f("tickets", "HoursToResolve", agg="avg", label="Hours")]),
         _tile("topic", "column", "Tickets by topic", (8, 7, 4, 5), "tickets", groupBy=[_f("tickets", "Topic")],
               values=[_f("tickets", "TicketId", agg="countrows", label="Tickets")]),
         _tile("list", "table", "Tickets", (0, 12, 12, 6), "tickets",
               columns=[_f("tickets", "TicketId"), _f("tickets", "OpenedOn"), _f("tickets", "Priority"), _f("tickets", "Status"),
                        _f("tickets", "Topic"), _f("tickets", "HoursToResolve")], sort=[{"by": "column:1", "dir": "desc"}], limit=200),
     ]},
]


def catalog() -> list[dict[str, Any]]:
    """The samples, and whether each is installed here."""
    here = {(item.get("folder"), item.get("name")): item["id"] for item in store.dashboards()}
    names = {v: k for k, v in IDS.items()}
    used = {board["key"]: sorted({names[f["dataset"]] for t in board["tiles"]
                                  for f in [{"dataset": t["dataset"]}, *t["groupBy"], *t["values"], *t["columns"], *t["filters"]]
                                  if f.get("dataset") in names}) for board in DASHBOARDS}
    return [{"key": board["key"], "name": board["name"], "description": board["description"],
             "datasets": [DATASETS[k]["name"] for k in used[board["key"]]],
             "adapters": sorted({DEMO_ADAPTERS[DATASETS[k]["adapter"]][0] for k in used[board["key"]]}),
             "installed": here.get((FOLDER, board["name"]))} for board in DASHBOARDS]


def _make_data(con: Any, key: str, made: dict[str, Any]) -> tuple[str, int]:
    """Write one dataset's synthetic rows as its Parquet file: (file name, rows)."""
    name = f"{IDS[key]}-{secrets.token_hex(4)}.parquet"
    target = settings.directory() / name
    target.parent.mkdir(parents=True, exist_ok=True)
    spec = DATASETS[key]
    if "after" in spec:
        raw = settings.directory() / f"{IDS[key]}-raw-{secrets.token_hex(4)}.parquet"
        con.execute(f"COPY ({spec['sql']}) TO {importer.quote_path(raw)} (FORMAT parquet)")
        sql = spec["after"].format(orders=importer.quote_path(raw), products=importer.quote_path(made["products"]))
        con.execute(f"COPY ({sql}) TO {importer.quote_path(target)} (FORMAT parquet, COMPRESSION zstd)")
        raw.unlink(missing_ok=True)
    else:
        con.execute(f"COPY ({spec['sql']}) TO {importer.quote_path(target)} (FORMAT parquet, COMPRESSION zstd)")
    rows = int(con.execute(f"SELECT COUNT(*) FROM read_parquet({importer.quote_path(target)})").fetchone()[0])
    made[key] = target
    return name, rows


def _dataset(key: str, file_name: str, rows: int, actor: str, when: str) -> dict[str, Any]:
    spec = DATASETS[key]
    path = settings.directory() / file_name
    language = "sql" if DEMO_ADAPTERS[spec["adapter"]][1] == "sql" else "aggregation-json"
    found = importer.describe(path)
    return {"id": IDS[key], "name": spec["name"], "folder": FOLDER, "description": NOTE, "refreshEveryMinutes": 0,
            "connectionId": spec["adapter"], "queryLanguage": language, "querySource": spec["query"],
            "collection": spec.get("collection", ""), "sourceKind": "", "inputs": [], "sample": True,
            "columns": importer.merge_columns(found, []), "status": "ready", "file": file_name, "rowCount": rows,
            "sizeBytes": path.stat().st_size, "refreshedAt": when, "createdBy": actor, "createdAt": when,
            "updatedBy": actor, "updatedAt": when}


def install(keys: list[str] | None, actor: str, *, replace: bool = False) -> dict[str, Any]:
    """Create the demo datasets (with their data), their relationships and the chosen sample dashboards in /Samples.
    Datasets already here are kept unless replace; a dashboard already here (same name in /Samples) is replaced
    only when replace."""
    chosen = [board for board in DASHBOARDS if keys is None or board["key"] in keys]
    if keys is not None and len(chosen) != len(set(keys)):
        unknown = sorted(set(keys) - {board["key"] for board in DASHBOARDS})
        raise ValueError(f"Unknown sample: {', '.join(unknown)}")
    when = store.now()
    created, kept = [], []
    con = importer.connect()
    made: dict[str, Any] = {}
    try:
        for key in ("branches", "products", "customers", "orders", "tickets", "targets"):   # products before orders
            current = store.dataset(IDS[key])
            current_file = importer.file_path(current.get("file") or "") if current and current.get("file") else None
            if current is not None and not replace and current_file is not None and current_file.exists():
                made[key] = current_file
                kept.append(key)
                continue
            file_name, rows = _make_data(con, key, made)
            store.save_dataset(_dataset(key, file_name, rows, actor, when))
            if current_file is not None and current_file.exists() and current_file.name != file_name:
                current_file.unlink(missing_ok=True)
            created.append(key)
    finally:
        con.close()
    relationships = 0
    for a, ac, b, bc in RELATIONSHIPS:
        try:
            clean = store.clean_relationship({"fromDataset": IDS[a], "fromColumn": ac, "toDataset": IDS[b], "toColumn": bc,
                                              "cardinality": "many-to-one", "note": "Sample model"})
        except ValueError:
            continue                                   # already related here
        store.save_relationship({"id": store.new_id("rel"), **clean, "createdBy": actor, "createdAt": when})
        relationships += 1
    dashboards = []
    for board in chosen:
        existing = next((d for d in store.dashboards() if d.get("folder") == FOLDER and d.get("name") == board["name"]), None)
        if existing is not None and not replace:
            dashboards.append({"id": existing["id"], "name": board["name"], "created": False})
            continue
        clean = store.clean_dashboard({"name": board["name"], "folder": FOLDER, "description": board["description"],
                                       "tiles": board["tiles"], "filters": []})
        record = {**(existing or {}), "id": existing["id"] if existing else store.new_id("dash"), **clean, "sample": board["key"],
                  "owner": (existing or {}).get("owner") or actor, "createdAt": (existing or {}).get("createdAt") or when,
                  "updatedBy": actor, "updatedAt": when}
        store.save_dashboard(record)
        dashboards.append({"id": record["id"], "name": board["name"], "created": True})
    return {"dashboards": dashboards, "datasets": {"created": [DATASETS[k]["name"] for k in created],
                                                  "kept": [DATASETS[k]["name"] for k in kept]},
            "relationships": relationships, "folder": FOLDER}
