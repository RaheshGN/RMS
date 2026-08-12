"""
Ayya Mess backend — Flask + SQLite.

This is the server-side counterpart to the localStorage-based order flow
in ayya-mess.html. It gives Master and the customer's browser a shared
place to read/write orders, so a confirmation made on one device is
immediately visible on another.

Local/dev run:
    pip install -r requirements.txt
    python app.py
Then point the frontend's API_BASE (near the top of the <script> tag) at
this server, e.g. http://<this-machine's-LAN-IP>:5000/api

Production (AWS) run — see DEPLOY.md for the full walkthrough:
    gunicorn -w 2 -b 0.0.0.0:5000 app:app
Set these environment variables (see .env.example):
    FLASK_DEBUG      "0" in production (default) — never turn this on for
                      anything internet-facing, it exposes a remote code
                      execution debugger.
    API_KEY           If set, every /api/* request (except /api/health)
                      must send it as an `X-API-Key` header. Leave unset
                      only for local/LAN testing.
    ALLOWED_ORIGIN     CORS origin to allow, e.g. https://ayyamess.com.
                      Defaults to "*" (fine for local testing, tighten
                      this once you have a real frontend domain).

Data model (matches the JS order object 1:1 so the frontend needs almost
no changes beyond swapping localStorage for fetch calls):
    id, items, total, source, customerId, bookingTimestamp, orderType,
    customerName, customerPhone, tableNo, status, confirmedAt,
    unavailableItems, unavailableNote, timestamp
"""

import json
import os
import sqlite3
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()  # reads .env if present, before printer.py reads its env vars
               # at import time; real env vars always take precedence

from flask import Flask, g, jsonify, request  # noqa: E402

import printer  # noqa: E402

DB_PATH = Path(__file__).parent / "ayya_mess.db"

FLASK_DEBUG = os.environ.get("FLASK_DEBUG", "0") == "1"
API_KEY = os.environ.get("API_KEY")  # None = auth disabled (local/dev only)
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*")

app = Flask(__name__)


# ---------------------------------------------------------------------------
# Auth — only active when API_KEY is set. Every /api/* route requires an
# `X-API-Key` header matching it, except the health check (used by load
# balancers / uptime monitors, which won't send the key).
# ---------------------------------------------------------------------------
@app.before_request
def check_api_key():
    if not API_KEY:
        return  # auth disabled — fine for local/LAN testing only
    if request.method == "OPTIONS":
        return  # let CORS preflight through
    if not request.path.startswith("/api/"):
        return
    if request.path == "/api/health":
        return
    if request.headers.get("X-API-Key") != API_KEY:
        return jsonify({"error": "Unauthorized"}), 401


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY,
            items TEXT NOT NULL,
            total REAL NOT NULL,
            source TEXT NOT NULL,
            customer_id TEXT,
            booking_timestamp INTEGER,
            order_type TEXT,
            customer_name TEXT,
            customer_phone TEXT,
            table_no TEXT,
            status TEXT NOT NULL,
            confirmed_at INTEGER,
            unavailable_items TEXT,
            unavailable_note TEXT,
            timestamp INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            prep_minutes INTEGER
        )
        """
    )
    # prep_minutes may not exist on a DB created before this field was
    # added — ALTER TABLE is a no-op (caught) if it's already there.
    try:
        conn.execute("ALTER TABLE orders ADD COLUMN prep_minutes INTEGER")
    except sqlite3.OperationalError:
        pass

    # Customer accounts — lets a customer's order history and personal
    # info follow them (by username/password) instead of only the
    # anonymous per-device id. Passwords are stored as given, matching
    # the simplicity of the hardcoded Master/Bill/Data role credentials
    # elsewhere in this app; swap in real hashing before using this for
    # anything beyond a small internal tool.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS customers (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            email TEXT,
            password TEXT NOT NULL,
            created_at INTEGER NOT NULL
        )
        """
    )
    # name/phone hold the customer's personal details, collected at
    # registration. Kept in their own columns (rather than reusing the
    # per-order customer_name/customer_phone fields) so they persist on
    # the account even before the customer places a first order. Added
    # via ALTER TABLE for DBs created before these columns existed — a
    # no-op (caught) if they're already there.
    for col in ("name TEXT", "phone TEXT"):
        try:
            conn.execute(f"ALTER TABLE customers ADD COLUMN {col}")
        except sqlite3.OperationalError:
            pass
    conn.commit()
    conn.close()


def row_to_order(row: sqlite3.Row) -> dict:
    """Convert a DB row back into the exact JSON shape the frontend uses."""
    return {
        "id": row["id"],
        "items": json.loads(row["items"]),
        "total": row["total"],
        "source": row["source"],
        "customerId": row["customer_id"],
        "bookingTimestamp": row["booking_timestamp"],
        "orderType": row["order_type"],
        "customerName": row["customer_name"],
        "customerPhone": row["customer_phone"],
        "tableNo": row["table_no"],
        "status": row["status"],
        "confirmedAt": row["confirmed_at"],
        "unavailableItems": json.loads(row["unavailable_items"]) if row["unavailable_items"] else None,
        "unavailableNote": row["unavailable_note"],
        "timestamp": row["timestamp"],
        "prepMinutes": row["prep_minutes"] if row["prep_minutes"] is not None else 15,
    }


def row_to_customer(row: sqlite3.Row) -> dict:
    """Convert a customers row into the JSON shape returned to the customer
    themselves after login/register. Deliberately minimal — name, phone,
    and signup date are personal details that stay out of this response;
    they're only ever exposed through row_to_customer_full, which backs
    the Data-role-only customer listing below."""
    return {
        "customerId": row["id"],
        "username": row["username"],
        "email": row["email"],
    }


def row_to_customer_full(row: sqlite3.Row) -> dict:
    """Full personal-details view of a customer — name, phone, email,
    signup date. Used only by GET /api/customers, which the frontend only
    ever renders inside the Data role's Customers tab."""
    return {
        "customerId": row["id"],
        "username": row["username"],
        "email": row["email"],
        "name": row["name"],
        "phone": row["phone"],
        "createdAt": row["created_at"],
    }


# ---------------------------------------------------------------------------
# CORS — the frontend may be served from a different origin/port (or opened
# as a local file), so allow it explicitly. No flask-cors dependency needed.
# ---------------------------------------------------------------------------
@app.after_request
def add_cors_headers(resp):
    resp.headers["Access-Control-Allow-Origin"] = ALLOWED_ORIGIN
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-API-Key"
    return resp


@app.route("/api/<path:_any>", methods=["OPTIONS"])
def cors_preflight(_any):
    return ("", 204)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.route("/api/health")
def health():
    return jsonify({"status": "ok"})


@app.route("/api/orders", methods=["GET"])
def list_orders():
    db = get_db()
    rows = db.execute("SELECT * FROM orders ORDER BY timestamp DESC").fetchall()
    return jsonify([row_to_order(r) for r in rows])


@app.route("/api/orders/<order_id>", methods=["GET"])
def get_order(order_id):
    db = get_db()
    row = db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        return jsonify({"error": "Order not found"}), 404
    return jsonify(row_to_order(row))


@app.route("/api/orders/<order_id>", methods=["PUT"])
def upsert_order(order_id):
    """Create the order if it doesn't exist yet, otherwise overwrite it with
    the payload as-is. The frontend already computes the full, correct order
    state client-side (confirm / flag-unavailable / replace-items /
    status-change all mutate the object the same way they always did) — this
    endpoint's job is just to persist whatever it's given and hand it back
    to every other client on the next poll."""
    body = request.get_json(force=True, silent=True)
    if not body:
        return jsonify({"error": "Request body must be JSON"}), 400
    if body.get("id") and body["id"] != order_id:
        return jsonify({"error": "Body id does not match URL id"}), 400

    import time

    now_ms = int(time.time() * 1000)
    db = get_db()
    db.execute(
        """
        INSERT INTO orders (
            id, items, total, source, customer_id, booking_timestamp,
            order_type, customer_name, customer_phone, table_no, status,
            confirmed_at, unavailable_items, unavailable_note, timestamp,
            updated_at, prep_minutes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            items=excluded.items,
            total=excluded.total,
            source=excluded.source,
            customer_id=excluded.customer_id,
            booking_timestamp=excluded.booking_timestamp,
            order_type=excluded.order_type,
            customer_name=excluded.customer_name,
            customer_phone=excluded.customer_phone,
            table_no=excluded.table_no,
            status=excluded.status,
            confirmed_at=excluded.confirmed_at,
            unavailable_items=excluded.unavailable_items,
            unavailable_note=excluded.unavailable_note,
            timestamp=excluded.timestamp,
            updated_at=excluded.updated_at,
            prep_minutes=excluded.prep_minutes
        """,
        (
            order_id,
            json.dumps(body.get("items", [])),
            body.get("total", 0),
            body.get("source", "customer"),
            body.get("customerId"),
            body.get("bookingTimestamp"),
            body.get("orderType"),
            body.get("customerName"),
            body.get("customerPhone"),
            body.get("tableNo"),
            body.get("status", "Awaiting Confirmation"),
            body.get("confirmedAt"),
            json.dumps(body["unavailableItems"]) if body.get("unavailableItems") else None,
            body.get("unavailableNote"),
            body.get("timestamp", now_ms),
            now_ms,
            body.get("prepMinutes", 15),
        ),
    )
    db.commit()
    row = db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    return jsonify(row_to_order(row))


@app.route("/api/orders/<order_id>", methods=["DELETE"])
def delete_order(order_id):
    db = get_db()
    db.execute("DELETE FROM orders WHERE id = ?", (order_id,))
    db.commit()
    return jsonify({"deleted": order_id})


@app.route("/api/orders/<order_id>/print", methods=["POST"])
def print_order_route(order_id):
    db = get_db()
    row = db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        return jsonify({"error": "Order not found"}), 404
    order = row_to_order(row)

    body = request.get_json(force=True, silent=True) or {}
    mode = body.get("mode")
    overrides = {k: v for k, v in body.items() if k != "mode"}

    try:
        result = printer.print_order(order, mode=mode, **overrides)
    except printer.PrintError as e:
        return jsonify({"success": False, "error": str(e)}), 502

    return jsonify({"success": True, **result})


# ---------------------------------------------------------------------------
# Customer accounts — register / login, so a customer's order history and
# personal details follow their username+password instead of just the
# anonymous per-device id.
# ---------------------------------------------------------------------------
@app.route("/api/customers/register", methods=["POST"])
def register_customer():
    body = request.get_json(force=True, silent=True)
    if not body:
        return jsonify({"error": "Request body must be JSON"}), 400

    username = (body.get("username") or "").strip()
    password = body.get("password") or ""
    email = (body.get("email") or "").strip()
    name = (body.get("name") or "").strip()
    phone = (body.get("phone") or "").strip()

    if not username or not password or not email or not name or not phone:
        return jsonify({"error": "Name, phone, email, username, and password are all required"}), 400

    import time

    db = get_db()
    existing = db.execute(
        "SELECT id FROM customers WHERE username = ?", (username,)
    ).fetchone()
    if existing:
        return jsonify({"error": "That username is already taken"}), 409

    customer_id = "cust-" + str(int(time.time() * 1000))
    db.execute(
        "INSERT INTO customers (id, username, email, password, name, phone, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (customer_id, username, email, password, name, phone, int(time.time() * 1000)),
    )
    db.commit()
    row = db.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
    return jsonify(row_to_customer(row)), 201


@app.route("/api/customers/login", methods=["POST"])
def login_customer():
    body = request.get_json(force=True, silent=True)
    if not body:
        return jsonify({"error": "Request body must be JSON"}), 400

    username = (body.get("username") or "").strip()
    password = body.get("password") or ""

    db = get_db()
    row = db.execute(
        "SELECT * FROM customers WHERE username = ?", (username,)
    ).fetchone()
    if row is None or row["password"] != password:
        return jsonify({"error": "Invalid username or password"}), 401

    return jsonify(row_to_customer(row))


@app.route("/api/customers", methods=["GET"])
def list_customers():
    """Every registered customer's personal details (name, phone, email,
    signup date). This is the one place that data is exposed — the
    frontend only calls it from the Data role's Customers tab. Note this
    endpoint has no per-role check of its own; like the rest of this app,
    access control is enforced by the frontend's role gate plus whatever
    API_KEY you've set (see check_api_key above), not by the backend
    knowing which "role" is asking."""
    db = get_db()
    rows = db.execute("SELECT * FROM customers ORDER BY created_at DESC").fetchall()
    return jsonify([row_to_customer_full(r) for r in rows])


init_db()  # also runs under gunicorn, which never executes the block below

if __name__ == "__main__":
    print(f"Ayya Mess backend starting — DB at {DB_PATH}")
    print(f"Printer mode: {printer.PRINTER_MODE} (set PRINTER_MODE env var to change)")
    if FLASK_DEBUG:
        print("WARNING: FLASK_DEBUG=1 — never run this in production, it allows remote code execution.")
    app.run(host="0.0.0.0", port=5000, debug=FLASK_DEBUG)
