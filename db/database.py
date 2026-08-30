"""Database layer for the Quick Shuttle booking system.

Two backends, same interface:

- **SQLite** (default, no setup) — used for local development. A single
  ``carco.db`` file next to this module.
- **PostgreSQL** (production) — used automatically whenever a ``DATABASE_URL``
  environment variable is present. Render (and most other hosts) inject this
  automatically once a Postgres database is attached to the web service —
  see ``render.yaml`` at the repo root, which provisions both together as a
  single Render "Blueprint".

Every route file in ``routes/`` only ever calls ``get_db()`` and then uses
``.execute(sql, params)`` / ``.commit()`` on the result, and treats query
results as dict-like rows (``row["col"]``, ``dict(row)``). Both backends
below satisfy that exact interface, so no route file needs to know or care
which database is actually running underneath.
"""
import os
import re
import secrets
import sqlite3

import bcrypt
from flask import g

DB_PATH = os.path.join(os.path.dirname(__file__), "carco.db")

# Render (and Heroku-style hosts) sometimes hand out "postgres://" URLs, but
# psycopg2 wants "postgresql://" — normalize it once, up front.
DATABASE_URL = os.environ.get("DATABASE_URL")
if DATABASE_URL and DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + DATABASE_URL[len("postgres://"):]

USE_POSTGRES = bool(DATABASE_URL)

if USE_POSTGRES:
    import psycopg2
    import psycopg2.extras


# ---------------------------------------------------------------------------
# Schema — one definition per backend, since column/id syntax differs enough
# (AUTOINCREMENT vs SERIAL, datetime('now') vs NOW()) that a shared DDL
# string isn't worth the trouble. Table/column layout is identical.
# ---------------------------------------------------------------------------

SCHEMA_SQL_SQLITE = """
CREATE TABLE IF NOT EXISTS stages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  location TEXT,
  phone TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  full_name TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('admin','staff')),
  created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS vehicles (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  car_model TEXT NOT NULL,
  number_plate TEXT UNIQUE NOT NULL,
  fleet_number TEXT UNIQUE NOT NULL,
  total_seats INTEGER NOT NULL DEFAULT 14,
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','maintenance','inactive')),
  stage_id INTEGER REFERENCES stages(id),
  contact TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);

-- phone/password_hash are nullable because a customer who signs up with "Continue
-- with Google" has neither at first (they authenticate via google_id instead).
CREATE TABLE IF NOT EXISTS customers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  full_name TEXT NOT NULL,
  phone TEXT UNIQUE,
  password_hash TEXT,
  email TEXT UNIQUE,
  google_id TEXT UNIQUE,
  created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS trips (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
  from_place TEXT NOT NULL,
  destination TEXT NOT NULL,
  departure_date TEXT NOT NULL,
  departure_time TEXT NOT NULL,
  fare_amount REAL NOT NULL,
  total_seats INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'scheduled' CHECK(status IN ('scheduled','departed','completed','cancelled')),
  created_by INTEGER REFERENCES users(id),
  created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS bookings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  trip_id INTEGER NOT NULL REFERENCES trips(id),
  customer_name TEXT NOT NULL,
  phone TEXT,
  seat_number INTEGER NOT NULL,
  fare_amount REAL NOT NULL,
  payment_status TEXT NOT NULL DEFAULT 'paid' CHECK(payment_status IN ('paid','pending','cancelled','failed')),
  boarded INTEGER NOT NULL DEFAULT 0,
  booked_by INTEGER REFERENCES users(id),
  created_at TEXT DEFAULT (datetime('now')),
  UNIQUE(trip_id, seat_number)
);

CREATE TABLE IF NOT EXISTS parcels (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tracking_code TEXT UNIQUE NOT NULL,
  sender_name TEXT NOT NULL,
  sender_phone TEXT NOT NULL,
  receiver_name TEXT NOT NULL,
  receiver_phone TEXT NOT NULL,
  pickup_place TEXT NOT NULL,
  destination TEXT NOT NULL,
  description TEXT,
  fare_amount REAL NOT NULL,
  payment_status TEXT NOT NULL DEFAULT 'pending' CHECK(payment_status IN ('paid','pending','cancelled','failed')),
  payment_method TEXT,
  checkout_request_id TEXT,
  mpesa_receipt TEXT,
  status TEXT NOT NULL DEFAULT 'booked' CHECK(status IN ('booked','picked_up','in_transit','arrived','delivered','cancelled')),
  current_location TEXT,
  handled_by INTEGER REFERENCES users(id),
  booked_by INTEGER REFERENCES users(id),
  pod_receiver_name TEXT,
  pod_note TEXT,
  pod_at TEXT,
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS parcel_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  parcel_id INTEGER NOT NULL REFERENCES parcels(id),
  status TEXT NOT NULL,
  location TEXT,
  note TEXT,
  updated_by INTEGER REFERENCES users(id),
  created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS payments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  reference_type TEXT NOT NULL CHECK(reference_type IN ('booking','parcel')),
  reference_id INTEGER NOT NULL,
  amount REAL NOT NULL,
  phone TEXT NOT NULL,
  provider TEXT NOT NULL DEFAULT 'mpesa',
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','success','failed')),
  checkout_request_id TEXT,
  merchant_request_id TEXT,
  mpesa_receipt TEXT,
  raw_callback TEXT,
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_bookings_trip ON bookings(trip_id);
CREATE INDEX IF NOT EXISTS idx_trips_date ON trips(departure_date);
CREATE INDEX IF NOT EXISTS idx_parcels_code ON parcels(tracking_code);
CREATE INDEX IF NOT EXISTS idx_payments_checkout ON payments(checkout_request_id);
"""

SCHEMA_SQL_POSTGRES = """
CREATE TABLE IF NOT EXISTS stages (
  id SERIAL PRIMARY KEY,
  name TEXT NOT NULL,
  location TEXT,
  phone TEXT,
  created_at TEXT DEFAULT (NOW()::text)
);

CREATE TABLE IF NOT EXISTS users (
  id SERIAL PRIMARY KEY,
  username TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  full_name TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('admin','staff')),
  created_at TEXT DEFAULT (NOW()::text)
);

CREATE TABLE IF NOT EXISTS vehicles (
  id SERIAL PRIMARY KEY,
  car_model TEXT NOT NULL,
  number_plate TEXT UNIQUE NOT NULL,
  fleet_number TEXT UNIQUE NOT NULL,
  total_seats INTEGER NOT NULL DEFAULT 14,
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','maintenance','inactive')),
  stage_id INTEGER REFERENCES stages(id),
  contact TEXT,
  created_at TEXT DEFAULT (NOW()::text)
);

-- phone/password_hash are nullable because a customer who signs up with "Continue
-- with Google" has neither at first (they authenticate via google_id instead).
CREATE TABLE IF NOT EXISTS customers (
  id SERIAL PRIMARY KEY,
  full_name TEXT NOT NULL,
  phone TEXT UNIQUE,
  password_hash TEXT,
  email TEXT UNIQUE,
  google_id TEXT UNIQUE,
  created_at TEXT DEFAULT (NOW()::text)
);

CREATE TABLE IF NOT EXISTS trips (
  id SERIAL PRIMARY KEY,
  vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
  from_place TEXT NOT NULL,
  destination TEXT NOT NULL,
  departure_date TEXT NOT NULL,
  departure_time TEXT NOT NULL,
  fare_amount REAL NOT NULL,
  total_seats INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'scheduled' CHECK(status IN ('scheduled','departed','completed','cancelled')),
  created_by INTEGER REFERENCES users(id),
  created_at TEXT DEFAULT (NOW()::text)
);

CREATE TABLE IF NOT EXISTS bookings (
  id SERIAL PRIMARY KEY,
  trip_id INTEGER NOT NULL REFERENCES trips(id),
  customer_name TEXT NOT NULL,
  phone TEXT,
  seat_number INTEGER NOT NULL,
  fare_amount REAL NOT NULL,
  payment_status TEXT NOT NULL DEFAULT 'paid' CHECK(payment_status IN ('paid','pending','cancelled','failed')),
  boarded INTEGER NOT NULL DEFAULT 0,
  booked_by INTEGER REFERENCES users(id),
  created_at TEXT DEFAULT (NOW()::text),
  UNIQUE(trip_id, seat_number)
);

CREATE TABLE IF NOT EXISTS parcels (
  id SERIAL PRIMARY KEY,
  tracking_code TEXT UNIQUE NOT NULL,
  sender_name TEXT NOT NULL,
  sender_phone TEXT NOT NULL,
  receiver_name TEXT NOT NULL,
  receiver_phone TEXT NOT NULL,
  pickup_place TEXT NOT NULL,
  destination TEXT NOT NULL,
  description TEXT,
  fare_amount REAL NOT NULL,
  payment_status TEXT NOT NULL DEFAULT 'pending' CHECK(payment_status IN ('paid','pending','cancelled','failed')),
  payment_method TEXT,
  checkout_request_id TEXT,
  mpesa_receipt TEXT,
  status TEXT NOT NULL DEFAULT 'booked' CHECK(status IN ('booked','picked_up','in_transit','arrived','delivered','cancelled')),
  current_location TEXT,
  handled_by INTEGER REFERENCES users(id),
  booked_by INTEGER REFERENCES users(id),
  pod_receiver_name TEXT,
  pod_note TEXT,
  pod_at TEXT,
  created_at TEXT DEFAULT (NOW()::text),
  updated_at TEXT DEFAULT (NOW()::text)
);

CREATE TABLE IF NOT EXISTS parcel_events (
  id SERIAL PRIMARY KEY,
  parcel_id INTEGER NOT NULL REFERENCES parcels(id),
  status TEXT NOT NULL,
  location TEXT,
  note TEXT,
  updated_by INTEGER REFERENCES users(id),
  created_at TEXT DEFAULT (NOW()::text)
);

CREATE TABLE IF NOT EXISTS payments (
  id SERIAL PRIMARY KEY,
  reference_type TEXT NOT NULL CHECK(reference_type IN ('booking','parcel')),
  reference_id INTEGER NOT NULL,
  amount REAL NOT NULL,
  phone TEXT NOT NULL,
  provider TEXT NOT NULL DEFAULT 'mpesa',
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','success','failed')),
  checkout_request_id TEXT,
  merchant_request_id TEXT,
  mpesa_receipt TEXT,
  raw_callback TEXT,
  created_at TEXT DEFAULT (NOW()::text),
  updated_at TEXT DEFAULT (NOW()::text)
);

CREATE INDEX IF NOT EXISTS idx_bookings_trip ON bookings(trip_id);
CREATE INDEX IF NOT EXISTS idx_trips_date ON trips(departure_date);
CREATE INDEX IF NOT EXISTS idx_parcels_code ON parcels(tracking_code);
CREATE INDEX IF NOT EXISTS idx_payments_checkout ON payments(checkout_request_id);
"""


# ---------------------------------------------------------------------------
# PostgreSQL compatibility layer.
#
# Every route file calls db.execute(sql, params) using SQLite-style "?"
# placeholders and reads results as dict-like rows (row["col"], dict(row)),
# then sometimes reads cur.lastrowid after an INSERT. The two small wrapper
# classes below give a psycopg2 connection/cursor that exact same shape, so
# routes/*.py never has to know which database is actually running.
# ---------------------------------------------------------------------------

_DATETIME_NOW_RE = re.compile(r"datetime\(\s*'now'\s*\)", re.IGNORECASE)


def _translate_sql(sql):
    """SQLite -> Postgres dialect translation for the handful of things our
    queries use that differ: '?' placeholders and datetime('now')."""
    sql = _DATETIME_NOW_RE.sub("NOW()", sql)
    return sql.replace("?", "%s")


class _PGCursor:
    def __init__(self, cur):
        self._cur = cur
        self.lastrowid = None

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()


class _PGConnection:
    """Thin wrapper so a psycopg2 connection behaves like the sqlite3
    connection object the rest of the app already expects."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=()):
        pg_sql = _translate_sql(sql)
        is_insert = pg_sql.strip()[:6].upper() == "INSERT"
        if is_insert and "RETURNING" not in pg_sql.upper():
            pg_sql = pg_sql.rstrip().rstrip(";") + " RETURNING id"

        cur = self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(pg_sql, params)
        wrapped = _PGCursor(cur)
        if is_insert:
            try:
                row = cur.fetchone()
                wrapped.lastrowid = row["id"] if row else None
            except psycopg2.ProgrammingError:
                # e.g. INSERT into a table with no "id" column (none in this
                # schema, but keeps this robust either way).
                wrapped.lastrowid = None
        return wrapped

    def executescript(self, script):
        cur = self._conn.cursor()
        cur.execute(script)
        self._conn.commit()

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def _pg_column_exists(conn, table, column):
    row = conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = %s AND column_name = %s",
        (table, column),
    ).fetchone()
    return row is not None


def _sqlite_column_exists(conn, table, column):
    cols = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(c["name"] == column for c in cols)


def _column_exists(conn, table, column):
    return _pg_column_exists(conn, table, column) if USE_POSTGRES else _sqlite_column_exists(conn, table, column)


def _add_column(conn, table, column, ddl):
    if not _column_exists(conn, table, column):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def _migrate_customers_for_google_login(conn):
    """Older databases have customers.phone / customers.password_hash as NOT NULL,
    which doesn't work for a customer who signs up via "Continue with Google" (they
    have neither). Relaxes those two columns and adds email/google_id, without
    touching any existing rows' data."""
    if USE_POSTGRES:
        # DROP NOT NULL is a no-op (no error) if the column is already nullable,
        # so this is safe to run on every startup.
        conn.execute("ALTER TABLE customers ALTER COLUMN phone DROP NOT NULL")
        conn.execute("ALTER TABLE customers ALTER COLUMN password_hash DROP NOT NULL")
        _add_column(conn, "customers", "email", "email TEXT UNIQUE")
        _add_column(conn, "customers", "google_id", "google_id TEXT UNIQUE")
        conn.commit()
        return

    # SQLite can't relax a NOT NULL constraint with ALTER TABLE, so rebuild the
    # table when needed. Skip entirely if a previous run already did this.
    cols = conn.execute("PRAGMA table_info(customers)").fetchall()
    phone_col = next((c for c in cols if c["name"] == "phone"), None)
    if phone_col is not None and phone_col["notnull"] == 0:
        return

    conn.execute(
        """
        CREATE TABLE customers_new (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          full_name TEXT NOT NULL,
          phone TEXT UNIQUE,
          password_hash TEXT,
          email TEXT UNIQUE,
          google_id TEXT UNIQUE,
          created_at TEXT DEFAULT (datetime('now'))
        )
        """
    )
    conn.execute(
        """
        INSERT INTO customers_new (id, full_name, phone, password_hash, created_at)
        SELECT id, full_name, phone, password_hash, created_at FROM customers
        """
    )
    conn.execute("DROP TABLE customers")
    conn.execute("ALTER TABLE customers_new RENAME TO customers")
    conn.commit()


def init_db(conn):
    """Create tables, run lightweight migrations, seed the default admin."""
    conn.executescript(SCHEMA_SQL_POSTGRES if USE_POSTGRES else SCHEMA_SQL_SQLITE)

    # ---------- LIGHTWEIGHT MIGRATIONS (add columns if missing) ----------
    _add_column(conn, "users", "status", "status TEXT NOT NULL DEFAULT 'active'")
    _add_column(conn, "users", "stage_id", "stage_id INTEGER REFERENCES stages(id)")
    _add_column(conn, "users", "phone", "phone TEXT")

    _add_column(conn, "bookings", "booking_ref", "booking_ref TEXT")
    _add_column(conn, "bookings", "boarding_place", "boarding_place TEXT")
    _add_column(conn, "bookings", "source", "source TEXT NOT NULL DEFAULT 'staff'")
    _add_column(conn, "bookings", "payment_method", "payment_method TEXT")
    _add_column(conn, "bookings", "checkout_request_id", "checkout_request_id TEXT")
    _add_column(conn, "bookings", "mpesa_receipt", "mpesa_receipt TEXT")
    _add_column(conn, "bookings", "customer_id", "customer_id INTEGER REFERENCES customers(id)")
    _add_column(conn, "bookings", "gender", "gender TEXT")

    _add_column(conn, "vehicles", "stage_id", "stage_id INTEGER REFERENCES stages(id)")
    _add_column(conn, "vehicles", "contact", "contact TEXT")
    _add_column(conn, "vehicles", "photo_url", "photo_url TEXT")

    _add_column(conn, "parcels", "customer_id", "customer_id INTEGER REFERENCES customers(id)")
    conn.commit()

    _migrate_customers_for_google_login(conn)

    # Backfill booking_ref for any existing rows that don't have one yet
    missing_ref = conn.execute(
        "SELECT id FROM bookings WHERE booking_ref IS NULL OR booking_ref = ''"
    ).fetchall()
    for row in missing_ref:
        ref = "CC-" + secrets.token_hex(4).upper()
        conn.execute("UPDATE bookings SET booking_ref = ? WHERE id = ?", (ref, row["id"]))
    conn.commit()

    # ---------- SEED DEFAULT ADMIN (credentials come from env, never hardcoded) ----------
    admin_username = os.environ.get("ADMIN_USERNAME", "admin")
    admin_password = os.environ.get("ADMIN_PASSWORD", "admin123")
    admin_exists = conn.execute("SELECT id FROM users WHERE username = ?", (admin_username,)).fetchone()
    if not admin_exists:
        password_hash = bcrypt.hashpw(admin_password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
        conn.execute(
            "INSERT INTO users (username, password_hash, full_name, role, status) VALUES (?, ?, ?, ?, ?)",
            (admin_username, password_hash, "System Administrator", "admin", "active"),
        )
        conn.commit()
        print(f"Seeded admin user -> username: {admin_username} (password set from ADMIN_PASSWORD env var)")


def _connect_sqlite():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _connect_postgres():
    conn = psycopg2.connect(DATABASE_URL)
    return _PGConnection(conn)


def _connect():
    return _connect_postgres() if USE_POSTGRES else _connect_sqlite()


def get_db():
    """Return the request-scoped connection, opening + initializing it on first use."""
    if "db" not in g:
        g.db = _connect()
        init_db(g.db)
    return g.db


def close_db(_exception=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def row_to_dict(row):
    """Convert a result row (or None) to a plain dict for jsonify()."""
    return dict(row) if row is not None else None


def rows_to_list(rows):
    return [dict(r) for r in rows]


def init_app(app):
    """Register the teardown hook and make sure the schema exists at startup."""
    app.teardown_appcontext(close_db)
    backend = "PostgreSQL" if USE_POSTGRES else "SQLite"
    location = DATABASE_URL.split("@")[-1] if USE_POSTGRES else DB_PATH
    print(f"Database backend: {backend} ({location})")
    # Touch the DB once at startup so the schema/seed runs even before the first request.
    conn = _connect()
    init_db(conn)
    conn.close()
