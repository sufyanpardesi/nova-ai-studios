"""Authenticated overview dashboard."""

from __future__ import annotations

from flask import Blueprint, current_app, g, redirect, render_template, url_for

from .. import auth, google_oauth, services

bp = Blueprint("dashboard", __name__, url_prefix="/app")


@bp.get("/")
def index():
    return redirect(url_for("dashboard.overview"))


@bp.get("/overview")
@auth.login_required
def overview():
    summary = services.dashboard_summary(g.user["id"])
    user = auth.get_user(g.user["id"])
    return render_template(
        "overview.html",
        summary=summary,
        user=user,
        studios=services.studio_catalog(),
        google=google_oauth.status(current_app.config),
    )
