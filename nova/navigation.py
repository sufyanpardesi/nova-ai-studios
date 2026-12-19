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
            {"slug": "channels", "label": "My Channels", "icon": "youtube", "endpoint": "modules.channels", "phase": 3, "live": True},
            {"slug": "studios", "label": "Content Studios", "icon": "studio", "endpoint": "modules.studios", "phase": 4, "live": True},
            {"slug": "intelligence", "label": "Channel Intelligence", "icon": "chart", "endpoint": "modules.intelligence", "phase": 5, "live": True},
            {"slug": "generator", "label": "Video Production", "icon": "generator", "endpoint": "modules.generator", "phase": 6, "live": True},
            {"slug": "trends", "label": "Trend Research", "icon": "trend", "endpoint": "modules.trends", "phase": 7, "live": True},
            {"slug": "calendar", "label": "Content Calendar", "icon": "calendar", "endpoint": "modules.calendar", "phase": 8, "live": True},
        ],
    },
    {
        "label": "Library",
        "items": [
            {"slug": "library", "label": "Video Library", "icon": "library", "endpoint": "modules.library", "phase": 8, "live": True},
            {"slug": "review", "label": "Review & Approval", "icon": "check", "endpoint": "modules.review", "phase": 8, "live": True},
            {"slug": "uploads", "label": "Upload Manager", "icon": "upload", "endpoint": "modules.uploads", "phase": 8, "live": True},
            {"slug": "history", "label": "Upload History", "icon": "history", "endpoint": "modules.history", "phase": 8, "live": True},
            {"slug": "analytics", "label": "Analytics", "icon": "chart", "endpoint": "modules.analytics", "phase": 8, "live": True},
            {"slug": "assistant", "label": "Studio Assistant", "icon": "help", "endpoint": "modules.assistant", "phase": 9, "live": True},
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
    "intelligence": {
        "title": "Channel Intelligence",
        "eyebrow": "Real-data insights",
        "icon": "chart",
        "phase": 5,
        "summary": "Understand the channels you actually connected using only metadata and public statistics returned by the authorised API.",
        "status": "Connect a YouTube channel to see real metadata. Unavailable metrics are labelled, never invented.",
        "bullets": [
            "Connected channel overview with real metadata",
            "Historical snapshots with capture timestamps",
            "Clear distinction between available and unavailable metrics",
            "Quota-aware API use with honest errors",
        ],
        "safety": "NOVA never displays fabricated views, subscribers or revenue and never accesses private analytics.",
    },
    "assistant": {
        "title": "Studio Assistant",
        "eyebrow": "Workspace helper",
        "icon": "help",
        "phase": 9,
        "summary": "A workspace assistant that only reads your own saved projects, scripts and research records.",
        "status": "Works entirely from your local NOVA records. No external AI provider is required.",
        "bullets": [
            "Summaries of saved projects, scripts and research",
            "Practical organisation suggestions from real records",
            "Clearly identifies missing information",
            "No access to other accounts, secrets or tokens",
        ],
        "safety": "The assistant cannot invent channels or statistics and never exposes credentials.",
    },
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
        "status": "Local source-recorded research workspace. No trend is invented without a saved source.",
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
        "status": "Plan production slots for your own projects and channels. Publishing is never automatic.",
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
        "status": "Local script, scene, storyboard and render-job tracking. No paid AI provider is required.",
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
        "status": "Private-by-default asset library and project files, scoped to your account.",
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
        "status": "Approve or reject your own projects with a recorded note before any upload step.",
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
        "status": "Manual, private-by-default upload queue. No automatic publishing to YouTube.",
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
        "status": "A per-user record of upload attempts, statuses and readable errors.",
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
        "status": "Shows real metadata only for authorised channels; unavailable metrics stay blank.",
        "bullets": [
            "Only authorised channel data",
            "Clear data source and refresh time",
            "No estimated or placeholder statistics",
            "Export and delete with your account",
        ],
        "safety": "NOVA will never display fabricated views, subscribers or revenue.",
    },
}
