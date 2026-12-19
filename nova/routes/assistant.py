"""Phase 9 Studio Assistant (local/manual, user-scoped, no paid API)."""

from __future__ import annotations

import uuid

from flask import abort, flash, g, redirect, render_template, request, url_for

from .. import auth, db
from ..security import client_ip, limiter
from .modules import bp


def _conv_or_404(conv_id: str, user_id: str):
    row = db.query_one("SELECT * FROM assistant_conversations WHERE id=? AND user_id=?", (conv_id, user_id))
    if row is None:
        abort(404)
    return row


def _local_reply(user_id: str, prompt: str) -> str:
    prompt_l = (prompt or "").lower()
    # Only use authenticated user's own data.
    channels = db.query_one("SELECT COUNT(*) AS c FROM channels WHERE user_id=? AND status='connected'", (user_id,))["c"]
    projects = db.query_one("SELECT COUNT(*) AS c FROM video_projects WHERE user_id=?", (user_id,))["c"]
    research = db.query_one("SELECT COUNT(*) AS c FROM research_records WHERE user_id=?", (user_id,))["c"]
    assets = db.query_one("SELECT COUNT(*) AS c FROM media_assets WHERE user_id=?", (user_id,))["c"]
    latest_projects = db.query_all("SELECT title, status FROM video_projects WHERE user_id=? ORDER BY updated_at DESC LIMIT 3", (user_id,))
    latest_research = db.query_all("SELECT topic, source_name FROM research_records WHERE user_id=? ORDER BY created_at DESC LIMIT 3", (user_id,))
    lines = []
    lines.append("Local Studio Assistant (no external AI provider configured).")
    lines.append("I can only use your own NOVA workspace data.")
    lines.append("")
    lines.append(f"Workspace snapshot: {channels} connected channel(s), {projects} project(s), {research} research record(s), {assets} library asset(s).")
    if latest_projects:
        lines.append("Recent projects: " + "; ".join([f"{r['title']} [{r['status']}]" for r in latest_projects]))
    if latest_research:
        lines.append("Recent research: " + "; ".join([f"{r['topic']} (source: {r['source_name']})" for r in latest_research]))
    lines.append("")
    if any(k in prompt_l for k in ["script", "כתוב", "اسکرپٹ"]):
        lines.append("Script suggestion (manual/local): start with a clear hook, one main point per scene, and a source/verification note. Open Video Production to save script/scenes.")
    elif any(k in prompt_l for k in ["idea", "topic", "content"]):
        lines.append("Content idea workflow: pick one studio, review saved research sources, define audience/language, then create a project in Studios/Production. I cannot invent verified facts or trends.")
    elif any(k in prompt_l for k in ["render", "video", "ffmpeg"]):
        lines.append("Rendering: use Video Production. Local FFmpeg is required for actual MP4 render; if missing, NOVA reports an honest error.")
    elif any(k in prompt_l for k in ["upload", "library", "file"]):
        lines.append("Library: use Video Library for private uploads/downloads. Files are user-scoped and validated by type/size.")
    elif any(k in prompt_l for k in ["research", "trend"]):
        lines.append("Research: save topics with source name/URL and timestamp in Trend Research. Do not treat unverified notes as confirmed trends.")
    else:
        lines.append("Ask me about: script planning, project next steps, research workflow, rendering, or library organization. For AI-generated replies, configure a free/local provider in future (not required now).")
    lines.append("")
    lines.append("Note: This is a local rule-based response, not an external LLM.")
    return "\n".join(lines)


@bp.get("/assistant")
@auth.login_required
def assistant():
    convs = db.query_all("SELECT * FROM assistant_conversations WHERE user_id=? ORDER BY updated_at DESC LIMIT 30", (g.user["id"],))
    active_id = request.args.get("c")
    active = None
    messages = []
    if active_id:
        row = db.query_one("SELECT * FROM assistant_conversations WHERE id=? AND user_id=?", (active_id, g.user["id"]))
        if row:
            active = row
            messages = db.query_all("SELECT * FROM assistant_messages WHERE conversation_id=? AND user_id=? ORDER BY created_at ASC LIMIT 200", (active_id, g.user["id"]))
    return render_template("assistant.html", conversations=convs, active=active, messages=messages)


@bp.post("/assistant/new")
@auth.login_required
def assistant_new():
    limiter().hit("assistant", f"ip:{client_ip()}")
    now = db.utc_now()
    cid = "asc_" + uuid.uuid4().hex
    db.execute("INSERT INTO assistant_conversations (id,user_id,title,created_at,updated_at) VALUES (?,?,?,?,?)", (cid, g.user["id"], "New conversation", now, now))
    return redirect(url_for("modules.assistant", c=cid))


@bp.post("/assistant/<conv_id>/send")
@auth.login_required
def assistant_send(conv_id: str):
    limiter().hit("assistant", f"ip:{client_ip()}")
    _conv_or_404(conv_id, g.user["id"])
    prompt = (request.form.get("prompt") or "").replace("\x00", " ").strip()[:4000]
    if not prompt:
        flash("Message is required.", "error")
        return redirect(url_for("modules.assistant", c=conv_id))
    now = db.utc_now()
    db.execute("INSERT INTO assistant_messages (id,conversation_id,user_id,role,content,provider,created_at) VALUES (?,?,?,?,?,?,?)",
               ("asm_" + uuid.uuid4().hex, conv_id, g.user["id"], "user", prompt, "user", now))
    reply = _local_reply(g.user["id"], prompt)
    db.execute("INSERT INTO assistant_messages (id,conversation_id,user_id,role,content,provider,created_at) VALUES (?,?,?,?,?,?,?)",
               ("asm_" + uuid.uuid4().hex, conv_id, g.user["id"], "assistant", reply, "local-rule", now))
    title = prompt[:60] + ("..." if len(prompt) > 60 else "")
    db.execute("UPDATE assistant_conversations SET title=?, updated_at=? WHERE id=? AND user_id=?", (title, now, conv_id, g.user["id"]))
    return redirect(url_for("modules.assistant", c=conv_id))
