"""Isolated, default-disabled promotion of one approved private YouTube video."""
from __future__ import annotations

from contextlib import closing
from hashlib import sha256
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import sqlite3
from time import time
from urllib.parse import urlencode

from .youtube_approval import canonical, verify_approval

SECONDS_PER_DAY = 86400
CHANNEL = r"UC[A-Za-z0-9_-]{22}"
VIDEO = r"[A-Za-z0-9_-]{11}"
ID = r"[0-9a-f]{32}"
SHA = r"[0-9a-f]{40}"


class GoogleVisibility:
    """No general API proxy, redirects, token refresh, or mutation retries."""
    def __init__(self, token: str):
        if not token or not re.fullmatch(r"[A-Za-z0-9._~-]+", token):
            raise ValueError("A short-lived editorial token is required.")
        self._token = token

    def _send(self, method, path, params, body=None, etag=None):
        headers = {"Authorization": "Bearer " + self._token, "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if etag:
            headers["If-Match"] = etag if etag.startswith(chr(34)) else chr(34) + etag + chr(34)
        with closing(HTTPSConnection("www.googleapis.com", timeout=12)) as connection:
            connection.request(method, path + "?" + urlencode(params),
                               body=canonical(body) if body is not None else None, headers=headers)
            response = connection.getresponse()
            if response.status != 200:
                raise RuntimeError("YouTube request failed; inspect provider state without retrying.")
            data = response.read(262145)
            if len(data) > 262144:
                raise RuntimeError("YouTube response exceeds the configured limit.")
            return json.loads(data)

    def channel(self):
        response = self._send("GET", "/youtube/v3/channels",
                              {"part": "id", "mine": "true", "maxResults": 2,
                               "fields": "nextPageToken,items(id)"})
        if response.get("nextPageToken") or len(response.get("items", [])) != 1:
            raise ValueError("OAuth must resolve exactly one channel.")
        return response["items"][0].get("id")

    def video(self, video_id):
        response = self._send("GET", "/youtube/v3/videos",
                              {"part": "snippet,status,processingDetails", "id": video_id,
                               "fields": "items(id,etag,snippet(channelId,title,description,tags,categoryId),"
                                         "status,processingDetails(processingStatus))"})
        if len(response.get("items", [])) != 1:
            raise ValueError("YouTube did not return the exact video.")
        return response["items"][0]

    def make_public(self, video_id, status, etag):
        return self._send("PUT", "/youtube/v3/videos", {"part": "status"},
                          {"id": video_id, "status": dict(status, privacyStatus="public")}, etag)


def _db(path: Path, mode: str):
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("A protected pre-initialized ledger is required.")
    return sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=5)


def _ids(channel_id, video_id, release):
    if not all(re.fullmatch(pattern, value) for pattern, value in
               ((CHANNEL, channel_id), (VIDEO, video_id), (SHA, release))):
        raise ValueError("Configure the exact channel, video and release.")


def _snapshot(raw: dict, channel_id: str, video_id: str, visibility: str):
    snippet, status = raw.get("snippet", {}), raw.get("status", {})
    etag = raw.get("etag", "")
    if (raw.get("id") != video_id or snippet.get("channelId") != channel_id or
            status.get("privacyStatus") != visibility or status.get("publishAt") or
            status.get("uploadStatus") != "processed" or
            raw.get("processingDetails", {}).get("processingStatus") != "succeeded" or
            not isinstance(etag, str) or not re.fullmatch(r'(?:"[A-Za-z0-9_./=+-]{1,128}"|[A-Za-z0-9_./=+-]{1,128})', etag)):
        raise ValueError("The video is not in the verified, processed, unscheduled state.")
    if (status.get("license") not in {"youtube", "creativeCommon"} or
            type(status.get("embeddable")) is not bool or
            type(status.get("publicStatsViewable")) is not bool):
        raise ValueError("Existing visibility settings cannot be safely preserved.")
    if not all(isinstance(snippet.get(k), str) for k in ("title", "description", "categoryId")):
        raise ValueError("Visible metadata is incomplete.")
    tags = snippet.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(x, str) for x in tags):
        raise ValueError("Video tags are not verifiable.")
    settings = {k: status[k] for k in ("license", "embeddable", "publicStatsViewable")}
    for field in ("selfDeclaredMadeForKids", "containsSyntheticMedia"):
        if field in status:
            if type(status[field]) is not bool:
                raise ValueError("Existing audience or disclosure settings cannot be safely preserved.")
            settings[field] = status[field]
    details = {k: snippet[k] for k in ("title", "description", "categoryId")}
    details["tags"] = tags
    details["status"] = settings
    details["madeForKids"] = status.get("madeForKids")
    return etag, details


def _confirmed_upload(path: Path, channel_id: str, video_id: str) -> tuple[str, str]:
    with closing(_db(path, "ro")) as db:
        if db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='youtube_private_readbacks'"
        ).fetchone() is None:
            raise ValueError("The exact video has no confirmed private readback receipt.")
        rows = db.execute(
            "SELECT u.idempotency_key, r.upload_release_sha FROM youtube_uploads u "
            "JOIN youtube_private_readbacks r ON r.idempotency_key=u.idempotency_key "
            "AND r.channel_id=u.channel_id AND r.video_id=u.video_id "
            "WHERE u.channel_id=? AND u.video_id=? AND u.status='CONFIRMED'",
            (channel_id, video_id),
        ).fetchall()
    if len(rows) != 1 or not all(isinstance(value, str) and re.fullmatch(pattern, value)
                                 for pattern, value in zip((ID, SHA), rows[0])):
        raise ValueError("The exact video has no confirmed private readback receipt.")
    return rows[0]


def preview(api, upload_ledger: Path, channel_id: str, video_id: str, release: str):
    """Prepare the exact preview to display before requesting a new signature."""
    _ids(channel_id, video_id, release)
    source, upload_release = _confirmed_upload(upload_ledger, channel_id, video_id)
    if api.channel() != channel_id:
        raise ValueError("OAuth channel does not match the approved channel.")
    etag, details = _snapshot(api.video(video_id), channel_id, video_id, "private")
    report = {"action": "publish_confirmed_youtube_video", "release_sha": release,
              "channel_id": channel_id, "video_id": video_id, "from": "private", "to": "public",
              "confirmed_upload_id": source, "verified_upload_release_sha": upload_release,
              "metadata_sha256": sha256(canonical(details)).hexdigest(),
              "provider_etag": etag}
    return report, details


def _reserve(path: Path, approval_id: str, channel_id: str, video_id: str, now: int):
    with closing(_db(path, "rw")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute(
            "SELECT 1 FROM youtube_publications WHERE approval_id=? OR video_id=? "
            "OR (channel_id=? AND (state='UNKNOWN' OR attempted_at>?)) LIMIT 1",
            (approval_id, video_id, channel_id, now - SECONDS_PER_DAY),
        ).fetchone():
            raise ValueError("Approval already used, a result is unresolved, or the daily limit was reached.")
        # UNKNOWN is committed before the network call. Crashes cannot reopen the attempt.
        db.execute("INSERT INTO youtube_publications(approval_id,channel_id,video_id,attempted_at,state) "
                   "VALUES (?,?,?,?,'UNKNOWN')", (approval_id, channel_id, video_id, now))


def publish(*, api, enabled: bool, approval: dict, signature: str, public_key: Path,
            upload_ledger: Path, publication_ledger: Path, channel_id: str, video_id: str,
            release: str) -> dict:
    if enabled is not True:
        raise ValueError("Public visibility changes are disabled.")
    _ids(channel_id, video_id, release)
    approval_id = approval.get("approval_id", "") if type(approval) is dict else ""
    if not isinstance(approval_id, str) or not re.fullmatch(ID, approval_id):
        raise ValueError("An exact owner approval is required.")
    # Reject invalid signatures before network use. A fresh provider preview is
    # validated again against this authenticated, exact payload before any change.
    keys = {"action", "release_sha", "channel_id", "video_id", "from", "to",
            "confirmed_upload_id", "verified_upload_release_sha", "metadata_sha256", "provider_etag", "approval_id"}
    signed = {k: approval.get(k) for k in keys}
    invariant = dict(action="publish_confirmed_youtube_video", release_sha=release,
                     channel_id=channel_id, video_id=video_id, **{"from": "private", "to": "public"})
    if any(signed[k] != v for k, v in invariant.items()):
        raise ValueError("Approval does not match the requested public visibility change.")
    try:
        verify_approval(approval, signature, signed, str(public_key))
    except ValueError:
        raise ValueError("Owner approval is missing, expired, or invalid.") from None
    report, before = preview(api, upload_ledger, channel_id, video_id, release)
    if canonical(dict(report, approval_id=approval_id)) != canonical(signed):
        raise ValueError("Video state or metadata changed after review.")
    now = int(time())
    verify_approval(approval, signature, signed, str(public_key), now=now)
    _reserve(publication_ledger, approval_id, channel_id, video_id, now)
    try:
        api.make_public(video_id, before["status"], report["provider_etag"])
        _, after = _snapshot(api.video(video_id), channel_id, video_id, "public")
        if canonical(after) != canonical(before):
            raise ValueError("The verified public metadata no longer matches the approval.")
        with closing(_db(publication_ledger, "rw")) as db, db:
            changed = db.execute("UPDATE youtube_publications SET state='CONFIRMED' "
                                 "WHERE approval_id=? AND state='UNKNOWN'", (approval_id,))
            if changed.rowcount != 1:
                raise RuntimeError("The attempt record was not reconciled.")
    except Exception:
        return {"status": "UNKNOWN", "video_id": video_id, "retry_allowed": False}
    return {"status": "CONFIRMED", "video_id": video_id, "visibility": "public"}
