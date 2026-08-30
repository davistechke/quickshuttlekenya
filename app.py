import os

from dotenv import load_dotenv
from flask import Flask, abort, redirect, send_from_directory
from flask_cors import CORS

load_dotenv()

from db import database  # noqa: E402  (must load env vars first)
from routes.auth import bp as auth_bp
from routes.bookings import bp as bookings_bp
from routes.customers import bp as customers_bp
from routes.fleet import bp as fleet_bp
from routes.mpesa import bp as mpesa_bp
from routes.parcels import bp as parcels_bp
from routes.public import bp as public_bp
from routes.sales import bp as sales_bp
from routes.stages import bp as stages_bp
from routes.trips import bp as trips_bp

PUBLIC_DIR = os.path.join(os.path.dirname(__file__), "public")


def create_app():
    # static_folder is disabled here (set to None) because we hand-roll the static/
    # page-serving route below — it needs full control to (a) serve pages at clean
    # URLs with no ".html" in the address bar and (b) 301-redirect any old ".html"
    # link so bookmarks/shares keep working without the extension ever showing up.
    app = Flask(__name__, static_folder=None)
    CORS(app)

    database.init_app(app)

    app.register_blueprint(auth_bp)
    app.register_blueprint(customers_bp)
    app.register_blueprint(fleet_bp)
    app.register_blueprint(trips_bp)
    app.register_blueprint(bookings_bp)
    app.register_blueprint(sales_bp)
    app.register_blueprint(parcels_bp)
    app.register_blueprint(stages_bp)
    app.register_blueprint(public_bp)
    app.register_blueprint(mpesa_bp)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    # The very first thing a visitor sees is the public booking page, not a login form.
    @app.get("/")
    def root():
        return send_from_directory(PUBLIC_DIR, "customer/index.html")

    # Staff/agent/admin sign-in. One shared login form (public/index.html) for both
    # roles — it sends everyone to /api/auth/login and then, based on the role that
    # comes back, bounces admins to /admin and staff/agents to their /orders
    # account. Kept at its own URL (rather than "/") now that "/" is the visitor page.
    @app.get("/login")
    def staff_login():
        return send_from_directory(PUBLIC_DIR, "index.html")

    # Admin panel entry point (client-side JS in admin.html bounces to /login to sign
    # in if there's no token yet, and back here after a successful admin login).
    @app.get("/admin")
    def admin_root():
        return send_from_directory(PUBLIC_DIR, "admin.html")

    # ---------- Everything else under public/ (assets + pages, clean URLs) ----------
    # One route handles both jobs:
    #  1. Real files (css/js/images/icons/manifest/etc.) are served as-is.
    #  2. A page request with no extension (e.g. /staff, /customer/about) is matched
    #     to its .html file on disk, but the file is served AT that clean URL — the
    #     browser's address bar never shows ".html".
    #  3. An old-style link that still ends in ".html" gets a permanent redirect to
    #     the clean version, so existing bookmarks/shared links keep working.
    @app.get("/<path:subpath>")
    def serve_public(subpath):
        if ".." in subpath.split("/"):
            abort(404)

        # These two files are both literally named index.html but live in different
        # folders and are reached through different clean URLs ("/login" and "/"),
        # so they need explicit handling before the generic ".html" stripping below.
        if subpath == "index.html":
            return redirect("/login", code=301)
        if subpath == "customer/index.html":
            return redirect("/", code=301)

        if subpath.endswith(".html"):
            return redirect("/" + subpath[: -len(".html")], code=301)

        full_path = os.path.join(PUBLIC_DIR, subpath)
        if os.path.isfile(full_path):
            return send_from_directory(PUBLIC_DIR, subpath)

        if os.path.isfile(full_path + ".html"):
            return send_from_directory(PUBLIC_DIR, subpath + ".html")

        abort(404)

    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 3000))
    app.run(host="0.0.0.0", port=port, debug=True)
