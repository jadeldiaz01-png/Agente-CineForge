from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

_GRAPH_VERSION = re.compile(r"^v[0-9]+\.[0-9]+$")
_PAGE_ID = re.compile(r"^[0-9]{1,32}$")
_CURSOR = re.compile(r"^[!-~]{1,1024}$")
_DEFAULT_FIELDS = "id,message,created_time,permalink_url,shares,comments.summary(true),reactions.summary(true)"

Transport = Callable[[str, dict[str, str]], dict]


class MetaReadOnlyError(RuntimeError):
    """Sanitized configuration or Graph API failure."""


def load_meta_environment() -> None:
    """Load optional secrets file without overriding service-provided environment."""
    env_file = os.getenv("META_ENV_FILE", "").strip()
    if not env_file:
        return
    path = Path(env_file).expanduser()
    if not path.is_file():
        raise MetaReadOnlyError("META_ENV_FILE does not point to a readable file.")
    try:
        from dotenv import load_dotenv
    except ImportError as exc:
        raise MetaReadOnlyError("python-dotenv is required to load META_ENV_FILE.") from exc
    if not load_dotenv(dotenv_path=path, override=False):
        raise MetaReadOnlyError("META_ENV_FILE could not be loaded.")


def _graph_version() -> str:
    version = os.getenv("META_READONLY_GRAPH_VERSION", os.getenv("META_GRAPH_VERSION", "v27.0")).strip()
    if not _GRAPH_VERSION.fullmatch(version):
        raise MetaReadOnlyError("META_READONLY_GRAPH_VERSION must look like v27.0.")
    return version


def _configured_page() -> tuple[str, str, str, str]:
    load_meta_environment()
    page_id = os.getenv("META_PAGE_ID", "").strip()
    token = os.getenv("META_PAGE_ACCESS_TOKEN", "").strip()
    app_secret = os.getenv("META_APP_SECRET", "").strip()
    if not _PAGE_ID.fullmatch(page_id):
        raise MetaReadOnlyError("META_PAGE_ID must be a numeric Page ID.")
    if not token:
        raise MetaReadOnlyError("META_PAGE_ACCESS_TOKEN is not configured.")
    if not app_secret:
        raise MetaReadOnlyError("META_APP_SECRET is not configured.")
    return page_id, token, _graph_version(), app_secret


def _default_transport(version: str, path: str, params: dict[str, str]) -> dict:
    url = f"https://graph.facebook.com/{version}/{path.lstrip('/')}?{urlencode(params)}"
    request = Request(url, method="GET", headers={"Accept": "application/json"})
    try:
        with urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        payload = {}
        try:
            payload = json.loads(exc.read().decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
        error = payload.get("error", {}) if isinstance(payload, dict) else {}
        code = error.get("code", exc.code) if isinstance(error, dict) else exc.code
        raise MetaReadOnlyError(f"Meta Graph API rejected the read request (code {code}).") from None
    except (URLError, TimeoutError, OSError):
        raise MetaReadOnlyError("Meta Graph API could not be reached.") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise MetaReadOnlyError("Meta Graph API returned invalid JSON.") from None
    if not isinstance(payload, dict):
        raise MetaReadOnlyError("Meta Graph API returned an unexpected response.")
    if isinstance(payload.get("error"), dict):
        code = payload["error"].get("code", "unknown")
        raise MetaReadOnlyError(f"Meta Graph API rejected the read request (code {code}).")
    return payload


class MetaPageReadOnlyClient:
    """Read-only adapter bound to one configured Facebook Page."""

    def __init__(
        self,
        page_id: str,
        page_access_token: str,
        graph_version: str,
        app_secret: str,
        transport: Transport | None = None,
    ) -> None:
        if not _PAGE_ID.fullmatch(page_id):
            raise MetaReadOnlyError("Page ID must be numeric.")
        if not page_access_token.strip():
            raise MetaReadOnlyError("Page access token is required.")
        if not app_secret.strip():
            raise MetaReadOnlyError("Meta App Secret is required to sign server requests.")
        if not _GRAPH_VERSION.fullmatch(graph_version):
            raise MetaReadOnlyError("Graph API version is invalid.")
        self.page_id = page_id
        self._token = page_access_token.strip()
        self._app_secret = app_secret.strip()
        self.graph_version = graph_version
        self._transport = transport

    @classmethod
    def from_environment(cls) -> "MetaPageReadOnlyClient":
        page_id, token, version, app_secret = _configured_page()
        return cls(page_id, token, version, app_secret=app_secret)

    def _get(self, path: str, **params: str) -> dict:
        proof = hmac.new(self._app_secret.encode("utf-8"), self._token.encode("utf-8"), hashlib.sha256).hexdigest()
        query = {"access_token": self._token, "appsecret_proof": proof, **params}
        if self._transport:
            return self._transport(path, query)
        return _default_transport(self.graph_version, path, query)

    def page_info(self) -> dict:
        payload = self._get(self.page_id, fields="id,name")
        if str(payload.get("id", "")) != self.page_id:
            raise MetaReadOnlyError("Meta returned a Page ID that does not match the configured Page.")
        return {
            "page_id": self.page_id,
            "name": str(payload.get("name", "")),
            "graph_api_version": self.graph_version,
            "access": "read_only",
        }

    def published_posts(self, limit: int = 25, cursor: str = "") -> dict:
        try:
            page_size = int(limit)
        except (TypeError, ValueError):
            raise MetaReadOnlyError("limit must be an integer between 1 and 100.") from None
        if isinstance(limit, bool) or not 1 <= page_size <= 100:
            raise MetaReadOnlyError("limit must be between 1 and 100.")
        if cursor and not _CURSOR.fullmatch(cursor):
            raise MetaReadOnlyError("cursor has an invalid format.")
        params = {"limit": str(page_size), "fields": _DEFAULT_FIELDS}
        if cursor:
            params["after"] = cursor
        payload = self._get(f"{self.page_id}/published_posts", **params)
        rows = payload.get("data", [])
        if not isinstance(rows, list):
            raise MetaReadOnlyError("Meta returned an unexpected posts response.")
        posts = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            comments = row.get("comments", {})
            reactions = row.get("reactions", {})
            shares = row.get("shares", {})
            posts.append({
                "post_id": str(row.get("id", "")),
                "message": str(row.get("message", ""))[:1000],
                "created_time": row.get("created_time"),
                "permalink_url": row.get("permalink_url"),
                "shares": _count(shares),
                "comments": _summary_count(comments),
                "reactions": _summary_count(reactions),
            })
        paging = payload.get("paging", {})
        cursors = paging.get("cursors", {}) if isinstance(paging, dict) else {}
        next_cursor = cursors.get("after", "") if isinstance(cursors, dict) else ""
        return {
            "page_id": self.page_id,
            "posts": posts,
            "has_more": bool(paging.get("next")) if isinstance(paging, dict) else False,
            "next_cursor": str(next_cursor) if next_cursor else None,
            "source": "Meta Graph API Page published posts",
            "scope_note": "This endpoint does not return Facebook Reels and is not a global trend search.",
        }


def _count(value: object) -> int | None:
    if not isinstance(value, dict):
        return None
    count = value.get("count", value.get("total_count"))
    return count if isinstance(count, int) and not isinstance(count, bool) else None


def _summary_count(value: object) -> int | None:
    if not isinstance(value, dict):
        return None
    summary = value.get("summary")
    return _count(summary)
