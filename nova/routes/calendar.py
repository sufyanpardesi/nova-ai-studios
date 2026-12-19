"""Phase 8: Content Calendar (user-scoped scheduling, no publishing)."""

from __future__ import annotations

import uuid
from datetime import datetime

from flask import abort, flash, g, redirect, render_template, request, url_for

from .. import auth, db
from ..security import client_ip, ip_hash, limiter
from .modules import bp

STATUSES = {"planned": "Planned", "done": "Done", "cancelled": "Cancelled"}


def _clean(v: str, limit: int) -> str:
    return (v or "").replace("\x00", " ").strip()[:limit]


def _parse_dt(value: str) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    # Accept HTML datetime-local value (YYYY-MM-DDTHH:MM) or ISO.
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value, fmt).strftime("%Y-%m-%dT%H:%M")
        except ValueError:
            continue
    try:
        # last resort: fromisoformat
        return datetime.fromisoformat(value).strftime("%Y-%m-%dT%H:%M")
    except Exception:
        return None


def _schedule_or_404(item_id: str, user_id: str):
    row = db.query_one(
        """SELECT s.*, p.title AS project_title, c.title AS channel_title
           FROM schedules s
           LEFT JOIN video_projects p ON p.id = s.video_project_id AND p.user_id = s.user_id
           LEFT JOIN channels c ON c.id = s.channel_id AND c.user_id = s.user_id
           WHERE s.id = ? AND s.user_id = ?""",
        (item_id, user_id),
    )
    if row is None:
        abort(404)
    return row


@bp.get("/calendar")
@auth.login_required
def calendar():
    status_filter = (request.args.get("status") or "").strip()
    month = _clean(request.args.get("month", ""), 7)  # YYYY-MM
    q = _clean(request.args.get("q", ""), 100).lower()
    sql = """SELECT s.*, p.title AS project_title, c.title AS channel_title
             FROM schedules s
             LEFT JOIN video_projects p ON p.id = s.video_project_id AND p.user_id = s.user_id
             LEFT JOIN channels c ON c.id = s.channel_id AND c.user_id = s.user_id
             WHERE s.user_id = ?"""
    params = [g.user["id"]]
    if status_filter in STATUSES:
        sql += " AND s.status = ?"
        params.append(status_filter)
    if month and len(month) == 7:
        sql += " AND s.scheduled_for LIKE ?"
        params.append(month + "%")
    if q:
        like = f"%{q}%"
        sql += " AND (LOWER(COALESCE(s.title,'')) LIKE ? OR LOWER(COALESCE(s.notes,'')) LIKE ? OR LOWER(COALESCE(p.title,'')) LIKE ?)"
        params.extend([like, like, like])
    sql += " ORDER BY s.scheduled_for ASC, s.created_at DESC LIMIT 300"
    items = db.query_all(sql, tuple(params))
    projects = db.query_all("SELECT id, title, status FROM video_projects WHERE user_id=? ORDER BY updated_at DESC LIMIT 200", (g.user["id"],))
    channels = db.query_all("SELECT id, title FROM channels WHERE user_id=? ORDER BY connected_at DESC LIMIT 200", (g.user["id"],))
    edit_id = request.args.get("edit")
    edit_item = _schedule_or_404(edit_id, g.user["id"]) if edit_id else None
    return render_template("calendar.html", items=items, projects=projects, channels=channels,
                           statuses=STATUSES, status_filter=status_filter, month=month, q=q, edit_item=edit_item)


@bp.post("/calendar/save")
@auth.login_required
def calendar_save():
    limiter().hit("project", f"ip:{client_ip()}")
    limiter().hit("project", f"user:{g.user['id']}")
    item_id = _clean(request.form.get("item_id", ""), 80)
    title = _clean(request.form.get("title", ""), 120)
    notes = _clean(request.form.get("notes", ""), 2000)
    timezone_name = _clean(request.form.get("timezone", "UTC"), 40) or "UTC"
    scheduled_for = _parse_dt(request.form.get("scheduled_for", ""))
    status = request.form.get("status", "planned")
    project_id = _clean(request.form.get("project_id", ""), 80) or None
    channel_id = _clean(request.form.get("channel_id", ""), 80) or None

    errors = []
    if len(title) < 2:
        errors.append("Title is required.")
    if not scheduled_for:
        errors.append("A valid date/time is required.")
    if status not in STATUSES:
        errors.append("Invalid status.")
    if project_id:
        p = db.query_one("SELECT id FROM video_projects WHERE id=? AND user_id=?", (project_id, g.user["id"]))
        if not p:
            errors.append("Selected project was not found.")
    if channel_id:
        c = db.query_one("SELECT id FROM channels WHERE id=? AND user_id=?", (channel_id, g.user["id"]))
        if not c:
            errors.append("Selected channel was not found.")
    if errors:
        for e in errors:
            flash(e, "error")
        return redirect(url_for("modules.calendar", edit=item_id or None))

    now = db.utc_now()
    if item_id:
        existing = db.query_one("SELECT id FROM schedules WHERE id=? AND user_id=?", (item_id, g.user["id"]))
        if not existing:
            abort(404)
        db.execute(
            """UPDATE schedules SET title=?, notes=?, timezone=?, scheduled_for=?, status=?, video_project_id=?, channel_id=?, updated_at=?
               WHERE id=? AND user_id=?""",
            (title, notes, timezone_name, scheduled_for, status, project_id, channel_id, now, item_id, g.user["id"]),
        )
        db.audit(g.user["id"], "calendar.updated", f"Updated schedule {item_id[:12]}", ip_hash())
        flash("Schedule updated.", "success")
        return redirect(url_for("modules.calendar", edit=item_id))

    new_id = "sch_" + uuid.uuid4().hex
    db.execute(
        """INSERT INTO schedules (id,user_id,channel_id,video_project_id,title,notes,timezone,scheduled_for,status,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (new_id, g.user["id"], channel_id, project_id, title, notes, timezone_name, scheduled_for, status, now, now),
    )
    db.audit(g.user["id"], "calendar.created", f"Created schedule {title[:60]}", ip_hash())
    flash("Schedule created.", "success")
    return redirect(url_for("modules.calendar"))


@bp.post("/calendar/<item_id>/delete")
@auth.login_required
def calendar_delete(item_id: str):
    limiter().hit("project", f"ip:{client_ip()}")
    row = db.query_one("SELECT id FROM schedules WHERE id=? AND user_id=?", (item_id, g.user["id"]))
    if row is None:
        abort(404)
    db.execute("DELETE FROM schedules WHERE id=? AND user_id=?", (item_id, g.user["id"]))
    db.audit(g.user["id"], "calendar.deleted", f"Deleted schedule {item_id[:12]}", ip_hash())
    flash("Schedule deleted.", "success")
    return redirect(url_for("modules.calendar"))
