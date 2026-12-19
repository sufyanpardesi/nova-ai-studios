"""Phase 4 content studios: per-studio project workspaces.

Local-only. Projects are stored in the existing video_projects table and are
scoped to the authenticated user. No external APIs, no generation, no uploads.
"""

from __future__ import annotations

import uuid

from flask import abort, flash, g, redirect, render_template, request, url_for

from .. import auth, db
from ..security import client_ip, limiter
from .modules import bp

STUDIO_TEMPLATES = {
    "islamic": [
        ("reminder", "Reminder / reflection"),
        ("educational", "Educational explainer"),
        ("story", "History/story (source-backed)"),
    ],
    "cartoon": [
        ("episode", "Episode outline"),
        ("short", "Short skit"),
        ("character", "Character intro"),
    ],
    "story": [
        ("short_story", "Short story"),
        ("series", "Series episode"),
        ("moral", "Moral story"),
    ],
    "comedy": [
        ("sketch", "Sketch"),
        ("short", "Short gag"),
        ("series", "Series bit"),
    ],
    "facts": [
        ("explainer", "Fact explainer"),
        ("list", "List-style facts"),
        ("myth", "Myth vs fact"),
    ],
    "motivation": [
        ("lesson", "Life lesson"),
        ("story", "Motivational story"),
        ("short", "Short motivation"),
    ],
    "trending": [
        ("trend_breakdown", "Trend breakdown"),
        ("commentary", "Original commentary"),
        ("short", "Short reaction concept"),
    ],
    "custom": [
        ("general", "General project"),
        ("short", "Short-form"),
        ("long", "Long-form"),
    ],
}

FORMATS = {"short_9x16": "Short (9:16)", "long_16x9": "Long (16:9)"}
LANGUAGES = {"en": "English", "ur": "Urdu", "ar": "Arabic", "mixed": "Mixed"}
STATUSES = {
    "draft": "Draft",
    "in_production": "In production",
    "awaiting_review": "Awaiting review",
    "approved": "Approved",
    "rejected": "Rejected",
    "rendered": "Rendered",
    "uploaded": "Uploaded",
    "failed": "Failed",
}


def _studio_or_404(slug: str):
    studio = db.query_one("SELECT * FROM studios WHERE slug = ?", (slug,))
    if studio is None:
        abort(404)
    return studio


def _project_or_404(project_id: str, user_id: str):
    row = db.query_one(
        """SELECT p.*, s.slug AS studio_slug, s.name AS studio_name
           FROM video_projects p
           JOIN studios s ON s.id = p.studio_id
           WHERE p.id = ? AND p.user_id = ?""",
        (project_id, user_id),
    )
    if row is None:
        abort(404)
    return row


def _clean_text(value: str, limit: int) -> str:
    return (value or "").replace("\x00", " ").strip()[:limit]


def _studio_counts(user_id: str) -> dict[str, int]:
    rows = db.query_all(
        """SELECT studio_id, COUNT(*) AS c
           FROM video_projects WHERE user_id = ?
           GROUP BY studio_id""",
        (user_id,),
    )
    return {row["studio_id"]: int(row["c"]) for row in rows}


@bp.get("/studios")
@auth.login_required
def studios():
    studios_rows = db.query_all("SELECT * FROM studios ORDER BY sort_order ASC")
    counts = _studio_counts(g.user["id"])
    items = []
    total = 0
    for row in studios_rows:
        item = dict(row)
        item["project_count"] = counts.get(row["id"], 0)
        total += item["project_count"]
        items.append(item)
    return render_template(
        "studios.html",
        studios=items,
        total_projects=total,
    )


@bp.get("/studios/<slug>")
@auth.login_required
def studio_detail(slug: str):
    studio = _studio_or_404(slug)
    projects = db.query_all(
        """SELECT id, title, format, status, language, template_key, updated_at, created_at
           FROM video_projects
           WHERE user_id = ? AND studio_id = ?
           ORDER BY updated_at DESC, created_at DESC
           LIMIT 100""",
        (g.user["id"], studio["id"]),
    )
    templates = STUDIO_TEMPLATES.get(slug, STUDIO_TEMPLATES["custom"])
    return render_template(
        "studio_detail.html",
        studio=studio,
        projects=projects,
        templates=templates,
        formats=FORMATS,
        languages=LANGUAGES,
        statuses=STATUSES,
    )


@bp.post("/studios/<slug>/projects")
@auth.login_required
def studio_create_project(slug: str):
    limiter().hit("project", f"ip:{client_ip()}")
    limiter().hit("project", f"user:{g.user['id']}")
    studio = _studio_or_404(slug)
    title = _clean_text(request.form.get("title", ""), 120)
    description = _clean_text(request.form.get("description", ""), 2000)
    source_notes = _clean_text(request.form.get("source_notes", ""), 4000)
    template_key = _clean_text(request.form.get("template_key", ""), 60) or "general"
    format_key = request.form.get("format", "short_9x16")
    language = request.form.get("language", "en")

    errors = []
    if len(title) < 3:
        errors.append("Project title must be at least 3 characters.")
    if format_key not in FORMATS:
        errors.append("Choose a valid format.")
    if language not in LANGUAGES:
        errors.append("Choose a valid language.")
    allowed_templates = {key for key, _ in STUDIO_TEMPLATES.get(slug, STUDIO_TEMPLATES["custom"])}
    if template_key not in allowed_templates:
        template_key = next(iter(allowed_templates))

    if errors:
        for msg in errors:
            flash(msg, "error")
        return redirect(url_for("modules.studio_detail", slug=slug))

    now = db.utc_now()
    project_id = "prj_" + uuid.uuid4().hex
    db.execute(
        """INSERT INTO video_projects
           (id, user_id, channel_id, studio_id, script_id, title, description, language,
            source_notes, template_key, format, status, created_at, updated_at)
           VALUES (?, ?, NULL, ?, NULL, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)""",
        (
            project_id,
            g.user["id"],
            studio["id"],
            title,
            description,
            language,
            source_notes,
            template_key,
            format_key,
            now,
            now,
        ),
    )
    db.audit(
        g.user["id"],
        "studio.project_created",
        f"Created project in {studio['slug']}: {title[:80]}",
        "",
    )
    flash("Project created. You can refine it before any production step.", "success")
    return redirect(url_for("modules.studio_project", slug=slug, project_id=project_id))


@bp.get("/studios/<slug>/projects/<project_id>")
@auth.login_required
def studio_project(slug: str, project_id: str):
    studio = _studio_or_404(slug)
    project = _project_or_404(project_id, g.user["id"])
    if project["studio_slug"] != slug:
        abort(404)
    templates = STUDIO_TEMPLATES.get(slug, STUDIO_TEMPLATES["custom"])
    return render_template(
        "studio_project.html",
        studio=studio,
        project=project,
        templates=templates,
        formats=FORMATS,
        languages=LANGUAGES,
        statuses=STATUSES,
    )


@bp.post("/studios/<slug>/projects/<project_id>/update")
@auth.login_required
def studio_project_update(slug: str, project_id: str):
    limiter().hit("project", f"ip:{client_ip()}")
    limiter().hit("project", f"user:{g.user['id']}")
    studio = _studio_or_404(slug)
    project = _project_or_404(project_id, g.user["id"])
    if project["studio_slug"] != slug:
        abort(404)

    title = _clean_text(request.form.get("title", ""), 120)
    description = _clean_text(request.form.get("description", ""), 2000)
    source_notes = _clean_text(request.form.get("source_notes", ""), 4000)
    template_key = _clean_text(request.form.get("template_key", ""), 60) or "general"
    format_key = request.form.get("format", "short_9x16")
    language = request.form.get("language", "en")
    status = request.form.get("status", project["status"])

    errors = []
    if len(title) < 3:
        errors.append("Project title must be at least 3 characters.")
    if format_key not in FORMATS:
        errors.append("Choose a valid format.")
    if language not in LANGUAGES:
        errors.append("Choose a valid language.")
    if status not in STATUSES:
        errors.append("Choose a valid status.")
    allowed_templates = {key for key, _ in STUDIO_TEMPLATES.get(slug, STUDIO_TEMPLATES["custom"])}
    if template_key not in allowed_templates:
        template_key = next(iter(allowed_templates))

    if errors:
        for msg in errors:
            flash(msg, "error")
        return redirect(url_for("modules.studio_project", slug=slug, project_id=project_id))

    db.execute(
        """UPDATE video_projects
           SET title = ?, description = ?, language = ?, source_notes = ?,
               template_key = ?, format = ?, status = ?, updated_at = ?
           WHERE id = ? AND user_id = ?""",
        (
            title,
            description,
            language,
            source_notes,
            template_key,
            format_key,
            status,
            db.utc_now(),
            project_id,
            g.user["id"],
        ),
    )
    db.audit(g.user["id"], "studio.project_updated", f"Updated project {project_id[:12]}", "")
    flash("Project updated.", "success")
    return redirect(url_for("modules.studio_project", slug=slug, project_id=project_id))
