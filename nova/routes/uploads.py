"""Phase 8: Upload Manager (queue/status tracking only; NO real YouTube publishing)."""

from __future__ import annotations

import uuid

from flask import abort, flash, g, redirect, render_template, request, url_for

from .. import auth, db
from ..security import client_ip, ip_hash, limiter
from .modules import bp

STATUSES = {
    "queued": "Queued",
    "uploading": "Uploading (simulated/manual tracking)",
    "uploaded": "Marked uploaded",
    "failed": "Failed",
    "cancelled": "Cancelled",
}

ALLOWED = {
    "queued": {"uploading", "cancelled", "failed"},
    "uploading": {"uploaded", "failed", "cancelled", "queued"},
    "uploaded": {"failed"},
    "failed": {"queued", "cancelled"},
    "cancelled": {"queued"},
}


def _clean(v: str, limit: int) -> str:
    return (v or "").replace("\x00", " ").strip()[:limit]


def _upload_or_404(upload_id: str, user_id: str):
    row = db.query_one(
        """SELECT u.*, p.title AS project_title, c.title AS channel_title
           FROM uploads u
           LEFT JOIN video_projects p ON p.id = u.video_project_id AND p.user_id = u.user_id
           LEFT JOIN channels c ON c.id = u.channel_id AND c.user_id = u.user_id
           WHERE u.id = ? AND u.user_id = ?""",
        (upload_id, user_id),
    )
    if row is None:
        abort(404)
    return row


@bp.get("/uploads")
@auth.login_required
def uploads():
    status_filter = (request.args.get("status") or "").strip()
    q = _clean(request.args.get("q", ""), 100).lower()
    sql = """SELECT u.*, p.title AS project_title, c.title AS channel_title
             FROM uploads u
             LEFT JOIN video_projects p ON p.id=u.video_project_id AND p.user_id=u.user_id
             LEFT JOIN channels c ON c.id=u.channel_id AND c.user_id=u.user_id
             WHERE u.user_id=?"""
    params = [g.user["id"]]
    if status_filter in STATUSES:
        sql += " AND u.status=?"
        params.append(status_filter)
    if q:
        like = f"%{q}%"
        sql += " AND (LOWER(COALESCE(u.title,'')) LIKE ? OR LOWER(COALESCE(u.description,'')) LIKE ? OR LOWER(COALESCE(u.tags,'')) LIKE ? OR LOWER(COALESCE(p.title,'')) LIKE ?)"
        params.extend([like, like, like, like])
    sql += " ORDER BY u.created_at DESC LIMIT 300"
    rows = db.query_all(sql, tuple(params))
    projects = db.query_all("SELECT id,title,status FROM video_projects WHERE user_id=? ORDER BY updated_at DESC LIMIT 200", (g.user["id"],))
    channels = db.query_all("SELECT id,title FROM channels WHERE user_id=? ORDER BY connected_at DESC LIMIT 200", (g.user["id"],))
    edit_id = request.args.get("edit")
    edit_item = _upload_or_404(edit_id, g.user["id"]) if edit_id else None
    return render_template("uploads_manager.html", items=rows, projects=projects, channels=channels,
                           statuses=STATUSES, status_filter=status_filter, q=q, edit_item=edit_item,
                           allowed=ALLOWED)


@bp.post("/uploads/save")
@auth.login_required
def uploads_save():
    limiter().hit("project", f"ip:{client_ip()}")
    limiter().hit("project", f"user:{g.user['id']}")
    upload_id = _clean(request.form.get("upload_id", ""), 80)
    title = _clean(request.form.get("title", ""), 120)
    description = _clean(request.form.get("description", ""), 4000)
    tags = _clean(request.form.get("tags", ""), 500)
    destination = _clean(request.form.get("destination", ""), 120) or "youtube_private"
    status = request.form.get("status", "queued")
    project_id = _clean(request.form.get("project_id", ""), 80) or None
    channel_id = _clean(request.form.get("channel_id", ""), 80) or None
    scheduled_for = _clean(request.form.get("scheduled_for", ""), 40) or None

    errors = []
    if len(title) < 2:
        errors.append("Title is required.")
    if status not in STATUSES:
        errors.append("Invalid status.")
    if destination not in {"youtube_private", "manual", "local_archive"}:
        errors.append("Invalid destination.")
    if project_id and not db.query_one("SELECT id FROM video_projects WHERE id=? AND user_id=?", (project_id, g.user["id"])):
        errors.append("Selected project not found.")
    if channel_id and not db.query_one("SELECT id FROM channels WHERE id=? AND user_id=?", (channel_id, g.user["id"])):
        errors.append("Selected channel not found.")
    if errors:
        for e in errors: flash(e, "error")
        return redirect(url_for("modules.uploads", edit=upload_id or None))

    now = db.utc_now()
    if upload_id:
        existing = _upload_or_404(upload_id, g.user["id"])
        if status != existing["status"] and status not in ALLOWED.get(existing["status"], set()):
            flash(f"Cannot change upload status from {existing['status']} to {status}.", "error")
            return redirect(url_for("modules.uploads", edit=upload_id))
        err = existing["error_message"] or ""
        uploaded_at = existing["uploaded_at"]
        if status == "uploaded":
            uploaded_at = now
            err = ""
        elif status == "failed":
            err = _clean(request.form.get("error_message", err or "Marked as failed."), 500)
        elif status in {"queued", "cancelled"}:
            if status == "queued":
                err = ""
        db.execute("""UPDATE uploads SET title=?, description=?, tags=?, destination=?, status=?, video_project_id=?, channel_id=?,
                      error_message=?, scheduled_for=?, uploaded_at=?, updated_at=? WHERE id=? AND user_id=?""",
                   (title, description, tags, destination, status, project_id, channel_id, err, scheduled_for, uploaded_at, now, upload_id, g.user["id"]))
        db.execute("""INSERT INTO upload_jobs (id,user_id,upload_id,action,status,detail,created_at) VALUES (?,?,?,?,?,?,?)""",
                   ("upj_" + uuid.uuid4().hex, g.user["id"], upload_id, "status_change", status, f"{existing['status']}->{status}", now))
        db.audit(g.user["id"], "upload.updated", f"Upload {upload_id[:12]} -> {status}", ip_hash())
        flash("Upload item updated.", "success")
        return redirect(url_for("modules.uploads", edit=upload_id))

    new_id = "upl_" + uuid.uuid4().hex
    db.execute("""INSERT INTO uploads (id,user_id,channel_id,video_project_id,title,description,tags,destination,status,privacy_status,youtube_video_id,error_message,created_at,uploaded_at,scheduled_for,updated_at)
                  VALUES (?,?,?,?,?,?,?,?,?,'private',NULL,'',?,NULL,?,?)""",
               (new_id, g.user["id"], channel_id, project_id, title, description, tags, destination, status, now, scheduled_for, now))
    db.execute("""INSERT INTO upload_jobs (id,user_id,upload_id,action,status,detail,created_at) VALUES (?,?,?,?,?,?,?)""",
               ("upj_" + uuid.uuid4().hex, g.user["id"], new_id, "created", status, "Upload item created (no real publish)", now))
    db.audit(g.user["id"], "upload.created", f"Upload {title[:60]}", ip_hash())
    flash("Upload item created. No real YouTube publish was performed.", "success")
    return redirect(url_for("modules.uploads"))
