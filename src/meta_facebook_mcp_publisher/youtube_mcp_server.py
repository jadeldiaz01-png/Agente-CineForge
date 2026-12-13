from __future__ import annotations

import os
import sqlite3
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from . import youtube_readonly as readonly
from .youtube_approval import sealed_copy, verify_approval
from .gates import evaluate_platform_publish_gates
from .models import Platform, PlatformPublishRequest
from .platform_clients import YouTubeClient

server = FastMCP("cineforge-youtube")
_env_file_loaded = False


def _load_secret_file() -> None:
    """Load a user-supplied local env file; process env values take precedence."""
    global _env_file_loaded
    if _env_file_loaded:
        return
    env_file = os.getenv("YOUTUBE_ENV_FILE", "").strip()
    if env_file:
        path = Path(env_file).expanduser()
        if not path.is_file():
            raise FileNotFoundError("YOUTUBE_ENV_FILE does not point to a readable file.")
        try:
            from dotenv import load_dotenv
        except ImportError as exc:
            raise RuntimeError("Install the project with python-dotenv to load YOUTUBE_ENV_FILE.") from exc
        if not load_dotenv(dotenv_path=path, override=False):
            raise RuntimeError("The configured YOUTUBE_ENV_FILE could not be loaded.")
    _env_file_loaded = True


def _configured_client() -> tuple[YouTubeClient, str, str]:
    _load_secret_file()
    channel_id = os.getenv("YOUTUBE_CHANNEL_ID", "").strip()
    access_token = os.getenv("YOUTUBE_OAUTH_ACCESS_TOKEN", "").strip()
    refresh_token = os.getenv("YOUTUBE_OAUTH_REFRESH_TOKEN", "").strip()
    if not channel_id:
        raise ValueError("YOUTUBE_CHANNEL_ID is not configured.")
    if not (access_token or refresh_token):
        raise ValueError("Configure YouTube OAuth credentials before using this server.")
    return YouTubeClient(), channel_id, access_token


def _video_path(value: str) -> Path:
    root = Path(os.getenv("YOUTUBE_ALLOWED_VIDEO_DIR", "artifacts")).expanduser().resolve()
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    candidate = candidate.resolve()
    if not candidate.is_relative_to(root):
        raise ValueError("The video must be inside YOUTUBE_ALLOWED_VIDEO_DIR.")
    if not candidate.is_file() or candidate.suffix.lower() != ".mp4":
        raise ValueError("The video must be an existing MP4 file inside the allowed directory.")
    return candidate


def _ledger_path() -> Path:
    configured = os.getenv("YOUTUBE_LEDGER_PATH", "").strip()
    if not configured:
        raise ValueError("Configure a pre-created, protected YouTube approval ledger.")
    path = Path(configured).expanduser()
    if not path.is_absolute() or not path.is_file() or path.is_symlink():
        raise ValueError("The protected YouTube approval ledger is unavailable.")
    return path


def _open_ledger(**kwargs):
    return sqlite3.connect(_ledger_path().resolve().as_uri() + "?mode=rw", uri=True, **kwargs)


def _reserve_attempt(key: str, channel_id: str, limit: int) -> None:
    if not key.strip():
        raise ValueError("An idempotency_key is required.")
    db = _open_ledger(timeout=10, isolation_level=None)
    try:
        db.execute("PRAGMA busy_timeout=10000")
        db.execute(
            "CREATE TABLE IF NOT EXISTS youtube_uploads ("
            "idempotency_key TEXT PRIMARY KEY, channel_id TEXT NOT NULL, "
            "created_at TEXT NOT NULL, status TEXT NOT NULL, video_id TEXT)"
        )
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM youtube_uploads WHERE idempotency_key=?", (key,)).fetchone():
            db.rollback()
            raise ValueError("This idempotency_key was already used; reconcile the prior attempt before retrying.")
        if db.execute(
            "SELECT 1 FROM youtube_uploads WHERE channel_id=? "
            "AND status IN ('IN_PROGRESS', 'UNKNOWN') LIMIT 1",
            (channel_id,),
        ).fetchone():
            db.rollback()
            raise ValueError("A prior upload outcome is unresolved for this channel; reconcile before uploading.")
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        count = db.execute(
            "SELECT COUNT(*) FROM youtube_uploads WHERE channel_id=? AND created_at>=?",
            (channel_id, cutoff),
        ).fetchone()[0]
        if count >= limit:
            db.rollback()
            raise ValueError("The local 24-hour YouTube upload limit has been reached.")
        db.execute(
            "INSERT INTO youtube_uploads VALUES (?, ?, ?, 'IN_PROGRESS', NULL)",
            (key, channel_id, datetime.now(timezone.utc).isoformat()),
        )
        db.commit()
    finally:
        db.close()


def _finish_attempt(key: str, status: str, video_id: str | None, *,
                    verified_release: str | None = None) -> None:
    # A legacy CONFIRMED row never authorizes public visibility.
    if status not in {"CONFIRMED", "UNKNOWN"} or (status == "CONFIRMED") != bool(verified_release):
        raise ValueError("A confirmed upload requires verified readback provenance.")
    if verified_release and (not re.fullmatch(r"[a-f0-9]{40}", verified_release)
                             or not isinstance(video_id, str)
                             or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id)):
        raise ValueError("Verified upload provenance is incomplete.")
    db = _open_ledger(timeout=10)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute(
                "UPDATE youtube_uploads SET status=?, video_id=? "
                "WHERE idempotency_key=? AND status='IN_PROGRESS'",
                (status, video_id, key),
            )
            if changed.rowcount != 1:
                raise RuntimeError("The upload attempt could not be reconciled.")
            if verified_release:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS youtube_private_readbacks ("
                    "idempotency_key TEXT PRIMARY KEY, channel_id TEXT NOT NULL, "
                    "video_id TEXT NOT NULL UNIQUE, upload_release_sha TEXT NOT NULL)"
                )
                db.execute(
                    "INSERT INTO youtube_private_readbacks "
                    "SELECT idempotency_key, channel_id, video_id, ? "
                    "FROM youtube_uploads WHERE idempotency_key=?",
                    (verified_release, key),
                )
    finally:
        db.close()


@server.tool()
def youtube_channel_info() -> dict:
    """Return the channel ID and title associated with the configured OAuth credentials."""
    client, channel_id, access_token = _configured_client()
    return client.get_channel_info(access_token, channel_id)


@server.tool()
def upload_youtube_video(
    video_path: str,
    title: str,
    description: str,
    made_for_kids: bool,
    human_approved: bool = False,
    video_qc_passed: bool = False,
    originality_reviewed: bool = False,
    privacy_status: str = "private",
    tags: list[str] | None = None,
    category_id: str = "22",
    idempotency_key: str = "",
    owner_approval: dict | None = None,
    owner_signature: str = "",
) -> dict:
    """Upload a pre-staged MP4 as private after exact, one-use owner authorization.

    video_path must name a file under YOUTUBE_ALLOWED_VIDEO_DIR. The signature
    must bind the release, video bytes, channel, metadata, QC and originality.
    Public and unlisted uploads are rejected.
    """
    _load_secret_file()
    if os.getenv("YOUTUBE_PUBLISHING_ENABLED", "").lower() not in {"1", "true", "yes", "on"}:
        raise ValueError("YOUTUBE_PUBLISHING_ENABLED is off; upload blocked.")
    if privacy_status != "private":
        raise ValueError("This MCP only supports private uploads. Public and unlisted uploads are blocked.")
    if not owner_approval or not owner_signature:
        raise ValueError("A signed owner approval is required; caller flags are not approval.")
    if not re.fullmatch(r"[a-f0-9]{32}", idempotency_key):
        raise ValueError("Use the exact 32-character approval ID as the idempotency key.")
    release = os.getenv("YOUTUBE_APPROVED_RELEASE_SHA", "")
    if not re.fullmatch(r"[a-f0-9]{40}", release):
        raise ValueError("The reviewed staging release is not configured.")
    if not 1 <= len(title) <= 100 or len(description) > 5000:
        raise ValueError("Invalid title or description length.")
    if not re.fullmatch(r"[0-9]{1,4}", category_id):
        raise ValueError("Invalid YouTube category ID.")
    verified_tags = [tag.strip() for tag in (tags or [])]
    if (len(verified_tags) > 25 or any(not tag or "," in tag for tag in verified_tags)
            or sum(map(len, verified_tags)) > 400):
        raise ValueError("Invalid or excessive tags.")

    client, channel_id, access_token = _configured_client()
    with sealed_copy(_video_path(video_path)) as (path, digest, size):
        expected = {"version": 1, "action": "youtube.private_upload", "release_sha": release,
                    "approval_id": idempotency_key, "channel_id": channel_id,
                    "video_sha256": digest, "video_bytes": size, "title": title,
                    "description": description, "tags": verified_tags,
                    "category_id": category_id, "privacy_status": privacy_status,
                    "made_for_kids": made_for_kids, "video_qc_passed": video_qc_passed,
                    "originality_reviewed": originality_reviewed}
        verify_approval(owner_approval, owner_signature, expected,
                        os.getenv("YOUTUBE_OWNER_APPROVAL_PUBLIC_KEY_FILE", ""))
        # human_approved is retained for compatibility but never authorizes a write.
        limit = 1
        request = PlatformPublishRequest(
            platform=Platform.YOUTUBE, video_path=path, caption=description,
            idempotency_key=idempotency_key, human_approved=True,
            video_qc_passed=video_qc_passed, originality_reviewed=originality_reviewed,
            publishing_enabled=True, access_token=access_token, account_id=channel_id,
            daily_limit=limit, public_posting_audited=privacy_status != "public",
            metadata={"title": title, "tags": ",".join(verified_tags), "category_id": category_id,
                      "privacy_status": privacy_status, "made_for_kids": str(made_for_kids).lower()},
        )
        decision = evaluate_platform_publish_gates(request)
        if not decision.allowed:
            return {"ok": False, "status": "BLOCKED_BY_POLICY", "failed_gates": list(decision.failed_gates)}
        _reserve_attempt(idempotency_key, channel_id, limit)
        result = client.publish_video(request)
        remote_id = result.remote_id
        if not isinstance(remote_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", remote_id):
            remote_id = None
        verified = False
        if result.ok is True and result.status == "CONFIRMED" and remote_id:
            try:
                verified = client.verify_private_upload(access_token, channel_id, remote_id) is True
            except Exception:
                # The upload may already exist. Never retry or expose provider errors.
                verified = False
        if verified:
            _finish_attempt(idempotency_key, "CONFIRMED", remote_id, verified_release=release)
            return {"ok": True, "status": "CONFIRMED", "channel_id": channel_id,
                    "video_id": remote_id, "video_url": f"https://www.youtube.com/watch?v={remote_id}",
                    "error": None}
        _finish_attempt(idempotency_key, "UNKNOWN", remote_id)
        return {"ok": False, "status": "UNKNOWN", "channel_id": channel_id,
                "video_id": remote_id, "video_url": None,
                "error": "YOUTUBE_PRIVATE_READBACK_NOT_VERIFIED"}


def _read_channel() -> str:
    _load_secret_file()
    if os.getenv("YOUTUBE_EXTRA_READ_TOOLS_ENABLED", "").lower() not in {"1", "true", "yes", "on"}:
        raise ValueError("Extended YouTube read tools are disabled.")
    return os.getenv("YOUTUBE_CHANNEL_ID", "").strip()


@server.tool()
def youtube_analytics(start_date: str, end_date: str) -> dict:
    """Read non-monetary statistics for the verified channel; dates are YYYY-MM-DD."""
    return readonly.analytics(_read_channel(), start_date, end_date)


@server.tool()
def youtube_popular_videos(region: str = "DO", limit: int = 10) -> dict:
    """Read the regional YouTube mostPopular chart, not a universal trends feed."""
    return readonly.trends(_read_channel(), region, limit)


@server.tool()
def youtube_list_comments(video_id: str, limit: int = 10) -> dict:
    """List public comment threads on a video owned by the verified channel."""
    return readonly.comments(_read_channel(), video_id, limit)


@server.tool()
def youtube_list_playlists(limit: int = 10) -> dict:
    """List playlists owned by the verified channel without changing them."""
    return readonly.playlists(_read_channel(), limit)


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
