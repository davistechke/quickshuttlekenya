# Quick Shuttle Booking System — Flask edition

A 1:1 conversion of the original Node/Express + better-sqlite3 backend to
Flask + Python's stdlib `sqlite3`. The frontend (`public/`) is untouched —
it already calls relative `/api/...` paths, so it works against either backend
with no changes.

## Stack

- Flask (blueprints for each route group, mirroring the original Express routers)
- `sqlite3` (stdlib) for local development, **PostgreSQL** (via `psycopg2`)
  for production — same schema, same add-column-if-missing migrations, same
  default-admin seeding, on either backend. See "Database" below.
- PyJWT instead of `jsonwebtoken`
- `bcrypt` instead of `bcryptjs`
- `requests` instead of `fetch` for the PayHero M-Pesa integration

## Project layout

```
app.py                 Flask app factory + entry point
db/database.py         schema, migrations, admin seed, per-request connection
                        (SQLite locally, Postgres in production)
lib/refs.py            booking/tracking reference code generator
lib/payhero.py         PayHero STK push + callback parsing
middleware/auth.py     JWT auth decorator / blueprint-wide auth hook
routes/                one blueprint per route group (auth, fleet, trips,
                        bookings, sales, parcels, stages, public, mpesa)
public/                unchanged static frontend (served at "/")
render.yaml             Render Blueprint — provisions the web service + a
                        real managed Postgres database together
Procfile                `web: gunicorn app:app` (used by Render/Heroku-style
                        hosts that don't read render.yaml's startCommand)
```

## Database: SQLite locally, real Postgres in production

`db/database.py` supports two backends behind the exact same interface, so
every route file (`routes/*.py`) is unaware of which one is actually running:

- **No `DATABASE_URL` set** → SQLite, a single `db/carco.db` file. Zero
  setup, good for local development, but **not durable on most hosts** —
  Render's (and most PaaS) filesystems are ephemeral, so a SQLite file gets
  wiped on every deploy/restart.
- **`DATABASE_URL` set** → PostgreSQL, via `psycopg2`. This is a real,
  persistent database — data survives deploys, restarts, and scaling. Table
  layout, migrations, and the default-admin seed are identical to the
  SQLite path (see `SCHEMA_SQL_POSTGRES` in `db/database.py`).

You never need to write different SQL for the two — routes use SQLite-style
`?` placeholders throughout, and a small compatibility layer in
`db/database.py` translates those (and `datetime('now')`, and
`cur.lastrowid`) to Postgres equivalents transparently.

## Setup

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in JWT_SECRET, ADMIN_USERNAME/PASSWORD, PAYHERO_* etc.
python app.py
```

The server listens on `PORT` (default `3000`). On first run it creates
`db/carco.db` and seeds an admin user from `ADMIN_USERNAME` / `ADMIN_PASSWORD`
in your `.env` (never hardcoded — falls back to `admin` / `admin123` only if
those env vars are unset). Change them in production.

## The three panels

- **Admin panel** — `/admin` (or sign in at `/` with an admin account). Creates
  stages, onboards vehicles (registration number, contact, and which stage
  they belong to), creates staff/agent accounts and assigns them to a stage,
  and shows sales by employee.
- **Stage / agent panel** — staff sign in at `/` with the username + password
  the admin created for them. They land on `/orders.html` and only ever see
  the vehicles, trips, and bookings belonging to their own stage — the
  `/api/fleet`, `/api/trips`, and `/api/bookings` endpoints filter
  automatically by the stage on their account.
- **Customer-facing site** — `/customer/index.html`. Anyone can search trips,
  book a seat, send a parcel, and pay by M-Pesa as a guest, tracking things
  later by booking reference / tracking code. They can also create an
  account at `/customer/account.html` (phone + password) to see all their
  past trips and parcels in one place — booking/parcel creation auto-links
  to their account when they're signed in, no extra step required.

## Notes on the conversion

- **Auth**: `router.use(authenticate)` in Express became
  `middleware.auth.require_auth_blueprint(bp)`, which registers the same
  check as a Flask `before_request` hook on the whole blueprint. Routes that
  only sometimes require auth (like `/api/auth/me`) use the `@authenticate`
  decorator directly instead.
- **DB access**: one SQLite connection per request, opened lazily via
  Flask's `g` and closed in a `teardown_appcontext` hook (see
  `db/database.py`). WAL mode and foreign keys are enabled the same way the
  Node version did.
- **PayHero / M-Pesa**: `lib/payhero.py` is a direct port of
  `lib/payhero.js` — same env vars (`PAYHERO_USERNAME`, `PAYHERO_PASSWORD`,
  `PAYHERO_CHANNEL_ID`, `PUBLIC_BASE_URL`), same phone normalization, same
  defensive callback parsing.
- **Static frontend**: served via Flask's static handler
  (`static_folder="public", static_url_path=""`), with an explicit `/`
  route added so it maps to `public/index.html` (Flask's static handler
  doesn't do this by default).

## Deploying to Render (recommended — real database included)

This repo includes a **Render Blueprint** (`render.yaml`) that provisions a
web service and a real managed Postgres database together, wired up
automatically:

1. Push this repo to GitHub/GitLab.
2. In the Render dashboard: **New +** → **Blueprint**, point it at the repo.
   Render reads `render.yaml` and creates both the `quick-shuttle` web
   service and the `quick-shuttle-db` Postgres database in one go.
3. Render sets `DATABASE_URL` on the web service automatically (linked to
   the database it just created) and generates `JWT_SECRET` for you.
4. After the first deploy, open the web service's **Environment** tab and
   fill in the rest by hand (left blank in `render.yaml` on purpose —
   `sync: false`): `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `PUBLIC_BASE_URL`
   (your `https://xxx.onrender.com` URL, no trailing slash — PayHero needs
   this to confirm M-Pesa payments), and `PAYHERO_USERNAME` /
   `PAYHERO_PASSWORD` / `PAYHERO_CHANNEL_ID` if you're using M-Pesa.
5. Redeploy (or it picks the new env vars up on next restart). On first
   boot the app creates the schema in Postgres and seeds the admin account
   from `ADMIN_USERNAME` / `ADMIN_PASSWORD` — same as it would locally.

**Vehicle photo uploads** (`routes/fleet.py`) are saved to
`public/uploads/` on local disk, which — like SQLite — doesn't survive
redeploys on Render's free/standard plans (no attached persistent disk).
The rest of the app (bookings, parcels, sales, accounts) is completely
unaffected by this since it all lives in Postgres now; only vehicle photos
would need re-uploading after a deploy, or moving to something like a
Render persistent disk / S3 / Cloudinary if that matters for your use case.

## Deploying elsewhere (any host with a WSGI server)

Works the same way without Render's Blueprint — just set `DATABASE_URL` to
any Postgres instance you have (or leave it unset to keep using local
SQLite, if the host's disk is persistent) and run behind gunicorn:

```bash
pip install -r requirements.txt   # includes psycopg2-binary
gunicorn -w 4 -b 0.0.0.0:$PORT app:app
```

Remember to set `PUBLIC_BASE_URL` to your deployed URL — PayHero needs a
publicly reachable callback URL to confirm M-Pesa payments.
