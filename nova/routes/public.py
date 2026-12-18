"""Public pages: landing, health check and the Google boundary."""

from __future__ import annotations

from flask import Blueprint, Response, current_app, jsonify, render_template

from .. import db, google_oauth, services

bp = Blueprint("public", __name__)


@bp.get("/")
def landing():
    studios = services.studio_catalog()
    return render_template(
        "landing.html",
        studios=studios,
        google=google_oauth.status(current_app.config),
    )


@bp.get("/healthz")
def healthz():
    try:
        db.query_one("SELECT 1 AS ok")
        database = "ok"
        status_code = 200
    except Exception:
        current_app.logger.exception("health check database failure")
        database = "error"
        status_code = 503
    payload = {
        "status": "ok" if database == "ok" else "degraded",
        "app": current_app.config["APP_NAME"],
        "version": current_app.config["APP_VERSION"],
        "phase": current_app.config["PHASE"],
        "database": database,
        "time": db.utc_now(),
    }
    response = jsonify(payload)
    response.status_code = status_code
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/robots.txt")
def robots():
    body = "User-agent: *\nDisallow: /app\nDisallow: /auth\n"
    return Response(body, mimetype="text/plain")
