"""Phase 6 video production (local, free-only).

Implements project CRUD, script/scene planning, subtitle config, render jobs,
and actual local FFmpeg rendering when available. No paid APIs.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

from flask import abort, current_app, flash, g, redirect, render_template, request, url_for

from .. import auth, db
from ..security import client_ip, ip_hash, limiter
from .modules import bp

FORMATS = {"short_9x16": ("Short (9:16)", "1080", "1920"), "long_16x9": ("Long (16:9)", "1920", "1080")}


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


def _ffmpeg_path() -> str | None:
    return shutil.which("ffmpeg")


def _ffmpeg_version() -> str:
    path = _ffmpeg_path()
    if not path:
        return "Not available"
    try:
        out = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=10)
        first = (out.stdout or out.stderr or "").splitlines()
        return first[0][:160] if first else "Available"
    except Exception:
        return "Available (version unknown)"


def _render_dir(user_id: str) -> Path:
    d = Path(current_app.config["DATA_DIR"]) / "renders" / user_id
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _safe_duration_seconds(scenes_json: str, fallback: int = 5) -> int:
    try:
        scenes = json.loads(scenes_json or "[]")
        if isinstance(scenes, list):
            total = 0
            for s in scenes:
                if isinstance(s, dict):
                    total += max(1, min(int(s.get("duration") or 2), 30))
            if total > 0:
                return min(total, 120)
    except Exception:
        pass
    return fallback


def _run_render(job_id: str, user_id: str, project_id: str) -> None:
    job = db.query_one("SELECT * FROM render_jobs WHERE id=? AND user_id=?", (job_id, user_id))
    project = db.query_one("SELECT * FROM video_projects WHERE id=? AND user_id=?", (project_id, user_id))
    if not job or not project:
        return
    ffmpeg = _ffmpeg_path()
    now = db.utc_now()
    db.execute("UPDATE render_jobs SET status='running', started_at=?, progress=10 WHERE id=? AND user_id=?", (now, job_id, user_id))
    if not ffmpeg:
        db.execute("UPDATE render_jobs SET status='failed', error_message=?, finished_at=?, progress=100 WHERE id=? AND user_id=?",
                   ("FFmpeg is not available on this system. Install FFmpeg to render locally.", db.utc_now(), job_id, user_id))
        return
    try:
        fmt = project["format"] or "short_9x16"
        _, w, h = FORMATS.get(fmt, FORMATS["short_9x16"])
        duration = _safe_duration_seconds(project["source_notes"] or "[]", 5)  # source_notes not scenes; use config below
        # read config
        cfg = {}
        try:
            cfg = json.loads(job["config_json"] or "{}")
        except Exception:
            cfg = {}
        duration = max(2, min(int(cfg.get("duration") or duration or 5), 120))
        color = str(cfg.get("bg_color") or "black")
        if not re_safe_color(color):
            color = "black"
        out_dir = _render_dir(user_id)
        filename = f"{project_id[:12]}-{job_id[:12]}.mp4"
        out_path = out_dir / filename
        cmd = [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", f"color=c={color}:s={w}x{h}:d={duration}",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
            "-t", str(duration),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "28",
            "-c:a", "aac", "-shortest",
            str(out_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if proc.returncode != 0 or not out_path.exists() or out_path.stat().st_size == 0:
            err = (proc.stderr or proc.stdout or "Render failed.")[-500:]
            db.execute("UPDATE render_jobs SET status='failed', error_message=?, finished_at=?, progress=100 WHERE id=? AND user_id=?",
                       (err[:500], db.utc_now(), job_id, user_id))
            try:
                if out_path.exists() and out_path.stat().st_size == 0:
                    out_path.unlink()
            except Exception:
                pass
            return
        rel = str(out_path.relative_to(Path(current_app.config["DATA_DIR"])))
        # register output as media asset
        asset_id = "ast_" + uuid.uuid4().hex
        now2 = db.utc_now()
        db.execute(
            """INSERT INTO media_assets
               (id, user_id, kind, storage_path, mime_type, original_name, size_bytes, checksum, project_id, privacy_status, description, license, attribution, created_at)
               VALUES (?, ?, 'video', ?, 'video/mp4', ?, ?, '', ?, 'private', ?, '', '', ?)""",
            (asset_id, user_id, rel, f"{project['title'][:60]}.mp4", out_path.stat().st_size, project_id, "Rendered output (local FFmpeg)", now2),
        )
        db.execute("UPDATE render_jobs SET status='succeeded', finished_at=?, progress=100, output_path=?, output_asset_id=? WHERE id=? AND user_id=?",
                   (now2, rel, asset_id, job_id, user_id))
        db.execute("UPDATE video_projects SET status='rendered', updated_at=? WHERE id=? AND user_id=?", (now2, project_id, user_id))
    except subprocess.TimeoutExpired:
        db.execute("UPDATE render_jobs SET status='failed', error_message=?, finished_at=?, progress=100 WHERE id=? AND user_id=?",
                   ("Render timed out (limit 300s).", db.utc_now(), job_id, user_id))
    except Exception as exc:
        db.execute("UPDATE render_jobs SET status='failed', error_message=?, finished_at=?, progress=100 WHERE id=? AND user_id=?",
                   (f"Render error: {str(exc)[:200]}", db.utc_now(), job_id, user_id))


def re_safe_color(value: str) -> bool:
    return bool(re.fullmatch(r"[a-zA-Z]{1,20}|#[0-9a-fA-F]{6}", (value or "").strip()))


@bp.get("/generator")
@auth.login_required
def generator():
    projects = db.query_all(
        """SELECT p.id, p.title, p.format, p.status, p.updated_at, p.studio_id, s.name AS studio_name
           FROM video_projects p LEFT JOIN studios s ON s.id=p.studio_id
           WHERE p.user_id=? ORDER BY p.updated_at DESC LIMIT 100""",
        (g.user["id"],),
    )
    studios = db.query_all("SELECT id, name, slug FROM studios ORDER BY sort_order ASC")
    return render_template("production.html", projects=projects, studios=studios, formats=FORMATS, ffmpeg=_ffmpeg_version(), ffmpeg_available=bool(_ffmpeg_path()))


@bp.post("/generator/projects")
@auth.login_required
def generator_create_project():
    limiter().hit("project", f"ip:{client_ip()}")
    title = _clean(request.form.get("title", ""), 120)
    if len(title) < 3:
        flash("Project title must be at least 3 characters.", "error")
        return redirect(url_for("modules.generator"))
    format_key = request.form.get("format", "short_9x16")
    if format_key not in FORMATS:
        format_key = "short_9x16"
    studio_id = (request.form.get("studio_id") or "").strip() or None
    if studio_id:
        st = db.query_one("SELECT id FROM studios WHERE id=?", (studio_id,))
        if not st:
            studio_id = None
    now = db.utc_now()
    pid = "prj_" + uuid.uuid4().hex
    db.execute(
        """INSERT INTO video_projects (id, user_id, channel_id, studio_id, script_id, title, description, language, source_notes, template_key, format, status, created_at, updated_at)
           VALUES (?, ?, NULL, ?, NULL, ?, '', 'en', '', '', ?, 'draft', ?, ?)""",
        (pid, g.user["id"], studio_id, title, format_key, now, now),
    )
    db.audit(g.user["id"], "production.project_created", f"Created project {title[:80]}", ip_hash())
    flash("Project created.", "success")
    return redirect(url_for("modules.generator_project", project_id=pid))


@bp.get("/generator/<project_id>")
@auth.login_required
def generator_project(project_id: str):
    project = _project_or_404(project_id, g.user["id"])
    jobs = db.query_all("SELECT * FROM render_jobs WHERE user_id=? AND video_project_id=? ORDER BY created_at DESC LIMIT 20", (g.user["id"], project_id))
    script = None
    if project["script_id"]:
        script = db.query_one("SELECT * FROM scripts WHERE id=? AND user_id=?", (project["script_id"], g.user["id"]))
    if not script:
        script = db.query_one("SELECT * FROM scripts WHERE user_id=? AND channel_id IS NULL AND title=? ORDER BY updated_at DESC LIMIT 1", (g.user["id"], f"__project__{project_id}"))
    assets = db.query_all("SELECT id, original_name, kind FROM media_assets WHERE user_id=? ORDER BY created_at DESC LIMIT 50", (g.user["id"],))
    return render_template("production_detail.html", project=project, jobs=jobs, script=script, assets=assets, formats=FORMATS, ffmpeg=_ffmpeg_version(), ffmpeg_available=bool(_ffmpeg_path()))


@bp.post("/generator/<project_id>/save")
@auth.login_required
def generator_save(project_id: str):
    limiter().hit("project", f"ip:{client_ip()}")
    project = _project_or_404(project_id, g.user["id"])
    title = _clean(request.form.get("title", ""), 120) or project["title"]
    description = _clean(request.form.get("description", ""), 4000)
    language = _clean(request.form.get("language", "en"), 20) or "en"
    format_key = request.form.get("format", project["format"])
    if format_key not in FORMATS:
        format_key = project["format"]
    script_body = _clean(request.form.get("script_body", ""), 20000)
    scenes = _clean(request.form.get("scenes", ""), 20000)
    narration = _clean(request.form.get("narration", ""), 5000)
    subtitles = _clean(request.form.get("subtitles", ""), 20000)
    status = request.form.get("status", project["status"])
    if status not in {"draft","in_production","awaiting_review","approved","rejected","rendered","uploaded","failed"}:
        status = project["status"]
    now = db.utc_now()
    db.execute("""UPDATE video_projects SET title=?, description=?, language=?, format=?, status=?, updated_at=? WHERE id=? AND user_id=?""",
               (title, description, language, format_key, status, now, project_id, g.user["id"]))
    # upsert script record
    script = db.query_one("SELECT id FROM scripts WHERE user_id=? AND title=? ORDER BY updated_at DESC LIMIT 1", (g.user["id"], f"__project__{project_id}"))
    if script:
        db.execute("""UPDATE scripts SET body=?, scenes=?, narration=?, subtitle_text=?, updated_at=?, language=? WHERE id=? AND user_id=?""",
                   (script_body, scenes, narration, subtitles, now, language, script["id"], g.user["id"]))
        script_id = script["id"]
    else:
        script_id = "scr_" + uuid.uuid4().hex
        db.execute("""INSERT INTO scripts (id,user_id,channel_id,studio_id,title,language,body,scenes,narration,storyboard,subtitle_text,status,created_at,updated_at)
                      VALUES (?,?,NULL,?,?,?, ?, ?, ?, '', ?, 'draft', ?, ?)""",
                   (script_id, g.user["id"], project["studio_id"], f"__project__{project_id}", language, script_body, scenes, narration, subtitles, now, now))
    db.execute("UPDATE video_projects SET script_id=?, updated_at=? WHERE id=? AND user_id=?", (script_id, now, project_id, g.user["id"]))
    db.audit(g.user["id"], "production.saved", f"Saved project {project_id[:12]}", ip_hash())
    flash("Project saved.", "success")
    return redirect(url_for("modules.generator_project", project_id=project_id))


@bp.post("/generator/<project_id>/render")
@auth.login_required
def generator_render(project_id: str):
    limiter().hit("project", f"ip:{client_ip()}")
    project = _project_or_404(project_id, g.user["id"])
    # save config
    duration = request.form.get("duration", "5")
    try:
        duration_i = max(2, min(int(duration), 120))
    except Exception:
        duration_i = 5
    bg_color = _clean(request.form.get("bg_color", "black"), 20) or "black"
    if not re_safe_color(bg_color):
        bg_color = "black"
    config = {"duration": duration_i, "bg_color": bg_color, "format": project["format"]}
    now = db.utc_now()
    job_id = "job_" + uuid.uuid4().hex
    db.execute("""INSERT INTO render_jobs (id,user_id,video_project_id,status,error_message,created_at,started_at,finished_at,output_path,progress,output_asset_id,config_json)
                  VALUES (?,?,?,'queued','',?,NULL,NULL,'',0,NULL,?)""",
               (job_id, g.user["id"], project_id, now, json.dumps(config)))
    db.audit(g.user["id"], "production.render_requested", f"Render job {job_id[:12]} for {project_id[:12]}", ip_hash())
    # Run synchronously (local). This is honest and simple.
    _run_render(job_id, g.user["id"], project_id)
    job = db.query_one("SELECT status, error_message FROM render_jobs WHERE id=? AND user_id=?", (job_id, g.user["id"]))
    if job and job["status"] == "succeeded":
        flash("Render completed. Output saved to your Library.", "success")
    else:
        msg = (job["error_message"] if job else "Render failed.")
        flash(f"Render failed: {msg}", "error")
    return redirect(url_for("modules.generator_project", project_id=project_id))


@bp.post("/generator/<project_id>/delete")
@auth.login_required
def generator_delete(project_id: str):
    limiter().hit("project", f"ip:{client_ip()}")
    project = _project_or_404(project_id, g.user["id"])
    db.execute("DELETE FROM video_projects WHERE id=? AND user_id=?", (project_id, g.user["id"]))
    db.audit(g.user["id"], "production.deleted", f"Deleted project {project_id[:12]}", ip_hash())
    flash("Project deleted.", "success")
    return redirect(url_for("modules.generator"))
