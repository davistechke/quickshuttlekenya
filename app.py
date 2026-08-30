import os

from dotenv import load_dotenv
from flask import Flask, send_from_directory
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


def create_app():
    app = Flask(__name__, static_folder="public", static_url_path="")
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

    # Flask's static handler serves any file under public/ (e.g. /css/style.css,
    # /customer/index.html) automatically since static_url_path="", but it doesn't
    # map "/" itself to a file — add that explicitly. The very first thing a visitor
    # sees is the public booking page, not a login form.
    @app.get("/")
    def root():
        return send_from_directory(app.static_folder, "customer/index.html")

    # Staff/agent/admin sign-in. One shared login form (public/index.html) for both
    # roles — it sends everyone to /api/auth/login and then, based on the role that
    # comes back, bounces admins to /admin and staff/agents to their /orders.html
    # account. Kept at its own URL (rather than "/") now that "/" is the visitor page.
    @app.get("/login")
    def staff_login():
        return send_from_directory(app.static_folder, "index.html")

    # Admin panel entry point (client-side JS in admin.html bounces to /login to sign
    # in if there's no token yet, and back here after a successful admin login).
    @app.get("/admin")
    def admin_root():
        return send_from_directory(app.static_folder, "admin.html")

    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 3000))
    app.run(host="0.0.0.0", port=port, debug=True)
