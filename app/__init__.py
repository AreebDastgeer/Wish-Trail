"""WISH_TRAIL application package and app factory."""

import inspect
import os

from flask import Flask, jsonify
from flask_wtf.csrf import CSRFProtect

from app.config import ProductionConfig, config_by_name
from app.extensions import db, limiter, migrate


csrf = CSRFProtect()


def _resolve_config(config):
    """Return a config instance from None, a name, a config class, or an instance."""
    if config is None:
        config = (os.environ.get("FLASK_ENV") or "").strip() or "development"
    if isinstance(config, str):
        try:
            config = config_by_name[config]
        except KeyError:
            valid = ", ".join(sorted(config_by_name))
            raise ValueError(
                f"Unknown config {config!r}. Valid names: {valid}"
            ) from None
    if inspect.isclass(config):
        if issubclass(config, ProductionConfig):
            ProductionConfig.validate()
        return config()
    if isinstance(config, ProductionConfig):
        ProductionConfig.validate()
    return config


def create_app(config=None):
    flask_app = Flask(__name__)
    resolved = _resolve_config(config)
    flask_app.config.from_object(resolved)

    if isinstance(resolved, ProductionConfig):
        # Render terminates TLS and forwards requests through one proxy hop.
        # gunicorn does not copy X-Forwarded-For into REMOTE_ADDR, so without
        # this Flask-Limiter would key every user on the proxy's IP. x_proto and
        # x_host make request.scheme/host reflect the public URL, which
        # Flask-WTF's strict HTTPS Referer check compares against.
        from werkzeug.middleware.proxy_fix import ProxyFix

        flask_app.wsgi_app = ProxyFix(
            flask_app.wsgi_app, x_for=1, x_proto=1, x_host=1
        )

    if isinstance(resolved, ProductionConfig):
        # Under gunicorn, route app logs through gunicorn's error logger so they
        # reach Render's log stream (stderr) regardless of Flask's default handler.
        import logging

        gunicorn_logger = logging.getLogger("gunicorn.error")
        if gunicorn_logger.handlers:
            flask_app.logger.handlers = gunicorn_logger.handlers
            flask_app.logger.setLevel(gunicorn_logger.level or logging.INFO)
            flask_app.logger.propagate = False

    db.init_app(flask_app)
    migrate.init_app(flask_app, db)
    limiter.init_app(flask_app)

    # CSRF approach: Flask-WTF CSRFProtect guards every state-changing request
    # (POST/PUT/PATCH/DELETE) app-wide. Form posts send the token in a hidden
    # "csrf_token" field; fetch() calls (e.g. static/js/recovery.js) send it in
    # the X-CSRFToken header, read from a <meta name="csrf-token"> tag.
    csrf.init_app(flask_app)

    # Import models so Flask-Migrate/Alembic see every table in db.metadata.
    from app import models  # noqa: F401
    from app.blueprints.commitment import commitment_bp
    from app.blueprints.journey import journey_bp
    from app.blueprints.landing import landing_bp
    from app.blueprints.paths import paths_bp
    from app.blueprints.wish import wish_bp

    flask_app.register_blueprint(landing_bp)
    flask_app.register_blueprint(wish_bp, url_prefix="/wish")
    flask_app.register_blueprint(paths_bp, url_prefix="/paths")
    flask_app.register_blueprint(commitment_bp, url_prefix="/commitment")
    flask_app.register_blueprint(journey_bp, url_prefix="/journey")

    from app.errors import register_error_handlers

    register_error_handlers(flask_app)

    @flask_app.get("/health")
    def health():
        # No database or external calls: must respond instantly.
        return jsonify(status="ok"), 200

    @flask_app.after_request
    def _security_headers(response):
        # Applied to every response (redirects, 404s and error pages included).
        # Scripts are restricted to 'self'; only styles allow 'unsafe-inline'
        # (ouija.js sets a CSS custom property via style.setProperty).
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        # "same-origin", not "no-referrer": Flask-WTF's CSRFProtect (strict SSL
        # mode, left on) requires a same-origin Referer on HTTPS POSTs. This
        # sends the Referer only to our own origin and never to other sites.
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    return flask_app
