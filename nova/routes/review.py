"""Phase 8: Review & Approval workflow (user-scoped, no publishing)."""

from __future__ import annotations

import uuid

from flask import abort, flash, g, redirect, render_template, request, url_for

from .. import auth, db
from ..security import client_ip, ip_hash, limiter
from .modules import bp

REVIEW_STATUSES = {
    "draft": "Draft",
    "awaiting_review": "Pending review",
    "approved": "Approved",
    "rejected": "Rejected",
}

ALLOWED_TRANSITIONS = {
    "draft": {"awaiting_review"},
    "awaiting_review": {"approved", "rejected", "draft"},
    "approved": {"awaiting_review", "draft"},
    "rejected": {"draft", "awaiting_review"},
    "in_production": {"awaiting_review", "draft"},
    "rendered": {"awaiting_review", "approved", "rejected"},
    "uploaded": {"awaiting_review"},
    "failed": {"draft", "awaiting_review"},
}


def _project_or_404(project_id: str, user_id: str):
    row = db.query_one(
        """SELECT p.*, s.name AS studio_name, s.slug AS studio_slug
           FROM video_projects p LEFT JOIN studios s ON s.id = p.studio_id
           WHERE p.id = ? AND p.user_id = ?""",
        (project_id, user_id),
    )
    if row is None:
        abort(404)
    return row


def _clean(v: str, limit: int) -> str:
    return (v or "").replace("\x00", " ").strip()[:limit]


@bp.get("/review")
@auth.login_required
def review():
    status_filter = (request.args.get("status") or "").strip()
    q = _clean(request.args.get("q", ""), 100).lower()
    sql = """SELECT p.id, p.title, p.status, p.updated_at, p.format, p.language, p.studio_id,
                    s.name AS studio_name, s.slug AS studio_slug
             FROM video_projects p LEFT JOIN studios s ON s.id = p.studio_id
             WHERE p.user_id = ?"""
    params = [g.user["id"]]
    if status_filter and status_filter in {"draft", "awaiting_review", "approved", "rejected", "rendered", "in_production", "failed", "uploaded"}:
        sql += " AND p.status = ?"
        params.append(status_filter)
    if q:
        sql += " AND (LOWER(p.title) LIKE ? OR LOWER(COALESCE(p.description,'')) LIKE ?)"
        like = f"%{q}%"
        params.extend([like, like])
    sql += " ORDER BY CASE p.status WHEN 'awaiting_review' THEN 0 WHEN 'draft' THEN 1 WHEN 'rejected' THEN 2 WHEN 'approved' THEN 3 ELSE 4 END, p.updated_at DESC LIMIT 200"
    projects = db.query_all(sql, tuple(params))
    counts = {}
    for row in db.query_all("SELECT status, COUNT(*) AS c FROM video_projects WHERE user_id=? GROUP BY status", (g.user["id"],)):
        counts[row["status"]] = int(row["c"])
    selected_id = request.args.get("project")
    selected = _project_or_404(selected_id, g.user["id"]) if selected_id else ( _project_or_404(projects[0]["id"], g.user["id"]) if projects else None)
    history = []
    if selected:
        history = db.query_all(
            """SELECT * FROM project_reviews WHERE user_id=? AND video_project_id=? ORDER BY created_at DESC, id DESC LIMIT 50""",
            (g.user["id"], selected["id"]),
        )
    return render_template("review.html", projects=projects, selected=selected, history=history, counts=counts,
                           status_filter=status_filter, q=q, review_statuses=REVIEW_STATUSES,
                           allowed=sorted(ALLOWED_TRANSITIONS.get(selected["status"], set()) if selected else []))


@bp.post("/review/<project_id>/decision")
@auth.login_required
def review_decision(project_id: str):
    limiter().hit("project", f"ip:{client_ip()}")
    limiter().hit("project", f"user:{g.user['id']}")
    project = _project_or_404(project_id, g.user["id"])
    new_status = (request.form.get("status") or "").strip()
    comment = _clean(request.form.get("comment", ""), 2000)
    allowed = ALLOWED_TRANSITIONS.get(project["status"], set())
    if new_status not in REVIEW_STATUSES and new_status != "draft":
        flash("Choose a valid review status.", "error")
        return redirect(url_for("modules.review", project=project_id))
    if new_status not in allowed:
        flash(f"Cannot change status from {project['status']} to {new_status}.", "error")
        return redirect(url_for("modules.review", project=project_id))
    if new_status in {"approved", "rejected"} and len(comment) < 2:
        flash("Please add a short review comment for approval/rejection.", "error")
        return redirect(url_for("modules.review", project=project_id))
    now = db.utc_now()
    db.execute("UPDATE video_projects SET status=?, updated_at=? WHERE id=? AND user_id=?", (new_status, now, project_id, g.user["id"]))
    db.execute(
        """INSERT INTO project_reviews (id, user_id, video_project_id, previous_status, new_status, comment, created_at)
           VALUES (?,?,?,?,?,?,?)""",
        ("rev_" + uuid.uuid4().hex, g.user["id"], project_id, project["status"], new_status, comment, now),
    )
    # Keep legacy approvals table in sync for approved/rejected decisions.
    if new_status in {"approved", "rejected"}:
        try:
            db.execute(
                """INSERT INTO approvals (id, user_id, video_project_id, decision, note, created_at)
                   VALUES (?,?,?,?,?,?)""",
                ("apr_" + uuid.uuid4().hex, g.user["id"], project_id, new_status, comment, now),
            )
        except Exception:
            pass
    db.audit(g.user["id"], "review.decision", f"{project_id[:12]}:{project['status']}->{new_status}", ip_hash())
    flash(f"Project moved to {REVIEW_STATUSES.get(new_status, new_status)}.", "success")
    return redirect(url_for("modules.review", project=project_id))
