"""Product navigation and honest module status metadata.

Every entry marked with a phase > 1 renders a "Coming soon" page. Nothing in
this file pretends that a module is connected or producing content.
"""

from __future__ import annotations

NAV_SECTIONS = [
    {
        "label": "Studio",
        "items": [
            {"slug": "overview", "label": "Overview", "icon": "grid", "endpoint": "dashboard.overview"},
            {"slug": "channels", "label": "My Channels", "icon": "youtube", "endpoint": "modules.channels", "phase": 3},
            {"slug": "studios", "label": "Content Studios", "icon": "studio", "endpoint": "modules.studios", "phase": 4},
            {"slug": "trends", "label": "Trend Research", "icon": "trend", "endpoint": "modules.trends", "phase": 7},
            {"slug": "calendar", "label": "Content Calendar", "icon": "calendar", "endpoint": "modules.calendar", "phase": 8},
            {"slug": "generator", "label": "Video Generator", "icon": "generator", "endpoint": "modules.generator", "phase": 6},
        ],
    },
    {
        "label": "Library",
        "items": [
            {"slug": "library", "label": "Video Library", "icon": "library", "endpoint": "modules.library", "phase": 8},
            {"slug": "review", "label": "Review & Approval", "icon": "check", "endpoint": "modules.review", "phase": 8},
            {"slug": "uploads", "label": "Upload Manager", "icon": "upload", "endpoint": "modules.uploads", "phase": 8},
            {"slug": "history", "label": "Upload History", "icon": "history", "endpoint": "modules.history", "phase": 8},
            {"slug": "analytics", "label": "Analytics", "icon": "chart", "endpoint": "modules.analytics", "phase": 8},
        ],
    },
    {
        "label": "Account",
        "items": [
            {"slug": "settings", "label": "Account Settings", "icon": "settings", "endpoint": "settings.account"},
            {"slug": "security", "label": "Security & Privacy", "icon": "shield", "endpoint": "settings.security"},
            {"slug": "help", "label": "Help & Support", "icon": "help", "endpoint": "settings.help_page"},
        ],
    },
]

MODULES = {
    "channels": {
        "title": "My Channels",
        "eyebrow": "Channel manager",
        "icon": "youtube",
        "phase": 3,
        "summary": "Connect your own YouTube channel with Google's official OAuth flow, then keep each channel's niche, language, audience and schedule independent.",
        "status": "YouTube connection is available only after owner-configured OAuth credentials and an encryption key are set. Real channel data is shown only after successful authorization.",
        "bullets": [
            "Official Google OAuth 2.0 connection with least-privilege read-only scope",
            "Multiple channels per user, each with isolated ownership",
            "Disconnect and authorization revocation controls",
            "No uploads and no channel changes without explicit owner approval",
        ],
        "safety": "A Google account does not automatically grant access to every YouTube channel. Channel access is verified from the YouTube API response, never assumed.",
    },
    "trends": {
        "title": "Trend Research",
        "eyebrow": "Research workspace",
        "icon": "trend",
        "phase": 7,
        "summary": "Discover topics from legitimate sources, record the retrieval date and evidence, and turn findings into original concepts for your channel.",
        "status": "No research provider is configured. No trend data is shown or invented.",
        "bullets": [
            "Separate Shorts and long-form trend views",
            "Source URL and retrieval timestamp on every record",
            "Transparent ranking without fabricated view counts",
            "Original script ideas only, never copied scripts",
        ],
        "safety": "Free API quotas and source terms will be documented before any provider is connected.",
    },
    "calendar": {
        "title": "Content Calendar",
        "eyebrow": "Planning",
        "icon": "calendar",
        "phase": 8,
        "summary": "Plan channel-specific production slots and keep your Shorts and long-form cadence visible in one schedule.",
        "status": "No schedule exists yet. The calendar becomes functional with the video library.",
        "bullets": [
            "Per-channel and per-studio planning",
            "Private uploads only, with explicit scheduling",
            "Timezone-aware dates using your profile preference",
            "Clear conflict and overlap warnings",
        ],
        "safety": "Scheduling will never publish a video publicly. Public visibility will always require a separate explicit owner action.",
    },
    "generator": {
        "title": "Video Generator",
        "eyebrow": "Production",
        "icon": "generator",
        "phase": 6,
        "summary": "The production pipeline will take a reviewed script through voice, visuals, subtitles, rendering and validation.",
        "status": "No AI provider, voice engine or render worker is configured in Phase 1.",
        "bullets": [
            "Script review before any generation",
            "Vertical 9:16 Shorts and horizontal 16:9 long-form",
            "Local FFmpeg rendering on this device where practical",
            "Quality checks and a preview before approval",
        ],
        "safety": "NOVA will not claim unlimited AI generation. Free-tier limits and local device performance will be disclosed for each engine.",
    },
    "library": {
        "title": "Video Library",
        "eyebrow": "Asset library",
        "icon": "library",
        "phase": 8,
        "summary": "Every draft, render and finished video will live in a per-user library with clear status and channel ownership.",
        "status": "Your library is empty because production modules are not active yet.",
        "bullets": [
            "Drafts, renders, approvals and failures in one place",
            "Channel-specific organisation",
            "Preview, approve, reject and retry",
            "Strict per-user ownership checks on every file",
        ],
        "safety": "Uploaded media will be validated by type and never executed. Phase 1 accepts no uploads.",
    },
    "review": {
        "title": "Review & Approval",
        "eyebrow": "Human control",
        "icon": "check",
        "phase": 8,
        "summary": "Nothing leaves your account without a human review step. Approvals and rejections will be recorded with a timestamp.",
        "status": "There is nothing to review yet.",
        "bullets": [
            "Preview before approval",
            "Approve or reject with a note",
            "Immutable approval record",
            "No automatic publication, ever",
        ],
        "safety": "A video must pass review before it can enter the private upload queue.",
    },
    "uploads": {
        "title": "Upload Manager",
        "eyebrow": "Private delivery",
        "icon": "upload",
        "phase": 8,
        "summary": "Queue approved videos for private YouTube upload, follow progress and retry failures with readable error details.",
        "status": "No YouTube channel is connected and no upload can be queued.",
        "bullets": [
            "Private visibility enforced at the database level",
            "Progress, retry and error handling",
            "Upload history per channel",
            "No public publishing path",
        ],
        "safety": "The schema constrains every upload row to privacy_status = 'private'. Changing that requires a deliberate future migration and owner confirmation.",
    },
    "history": {
        "title": "Upload History",
        "eyebrow": "Audit trail",
        "icon": "history",
        "phase": 8,
        "summary": "A permanent, per-user record of what was uploaded, to which channel, and when.",
        "status": "No uploads have been made.",
        "bullets": [
            "Channel and video identifiers",
            "Timestamps and status",
            "Failure reasons kept for diagnosis",
            "Exportable with your account data",
        ],
        "safety": "Upload history never contains OAuth tokens or client secrets.",
    },
    "analytics": {
        "title": "Analytics",
        "eyebrow": "Measurement",
        "icon": "chart",
        "phase": 8,
        "summary": "Real channel metrics will appear here only after an authorised channel connection and a documented data source.",
        "status": "No analytics provider is connected. No numbers are invented.",
        "bullets": [
            "Only authorised channel data",
            "Clear data source and refresh time",
            "No estimated or placeholder statistics",
            "Export and delete with your account",
        ],
        "safety": "NOVA will never display fabricated views, subscribers or revenue.",
    },
}
