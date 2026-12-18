"""Fail-closed Cloudflare Access origin for CineForge's YouTube MCP.

Cloudflare Managed OAuth handles discovery and authorization at the edge.
The origin independently validates the signed Access application assertion.
Never expose the local unauthenticated MCP directly through the tunnel.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import jwt
from jwt import PyJWKClient

PUBLIC_HOST = "youtube-mcp.jadeltechrd.com"
ALLOWED_HOSTS = {PUBLIC_HOST, PUBLIC_HOST + ":443", "127.0.0.1:8765"}
ALLOWED_ORIGINS = {"https://" + PUBLIC_HOST, "https://chatgpt.com"}
ENABLED_VALUES = {"1", "true", "yes", "on"}


def _enabled(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ENABLED_VALUES


@dataclass(frozen=True)
class AccessConfig:
    issuer: str
    audience: str
    owner_email: str

    @classmethod
    def from_env(cls) -> AccessConfig:
        domain = os.environ.get("CF_ACCESS_TEAM_DOMAIN", "").strip().lower()
        domain = domain.removeprefix("https://").rstrip("/")
        audience = os.environ.get("CF_ACCESS_AUD", "").strip()
        email = os.environ.get("CF_ACCESS_OWNER_EMAIL", "").strip().lower()
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,62})\.cloudflareaccess\.com", domain):
            raise ValueError("Configure a Cloudflare Access team domain.")
        if not re.fullmatch(r"[a-fA-F0-9]{64}", audience):
            raise ValueError("Configure the application-specific Access AUD.")
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            raise ValueError("Configure exactly one authorized owner email.")
        return cls("https://" + domain, audience, email)


class AccessVerifier:
    def __init__(self, config: AccessConfig):
        self.config = config
        self.keys = PyJWKClient(
            config.issuer + "/cdn-cgi/access/certs",
            cache_jwk_set=True, lifespan=300, timeout=5,
        )

    def __call__(self, token: str) -> bool:
        try:
            header = jwt.get_unverified_header(token)
            if (header.get("alg") != "RS256" or not isinstance(header.get("kid"), str)
                    or not header["kid"]):
                return False
            key = self.keys.get_signing_key_from_jwt(token).key
            claims = jwt.decode(
                token, key, algorithms=["RS256"],
                issuer=self.config.issuer, audience=self.config.audience,
                options={"require": ["exp", "iat", "iss", "aud", "sub", "email", "type"]},
            )
            return (
                claims.get("type") == "app"
                and isinstance(claims.get("sub"), str) and bool(claims["sub"])
                and isinstance(claims.get("email"), str)
                and claims["email"].lower() == self.config.owner_email
            )
        except Exception:
            # Malformed, expired, unknown key, JWKS outage: deny, never log JWTs.
            return False


class AccessGate:
    """Authenticate every HTTP request, including initialize and tools/list."""
    def __init__(self, app, verify: Callable[[str], bool]):
        self.app = app
        self.verify = verify
        self._slots = asyncio.Semaphore(8)

    @staticmethod
    async def deny(send, status: int):
        headers = [(b"content-type", b"text/plain"), (b"cache-control", b"no-store")]
        if status == 401:
            headers.append((b"www-authenticate", b"Bearer"))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": b"Access denied"})

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return

        def values(name):
            return [v for k, v in scope.get("headers", []) if k.lower() == name]

        if scope.get("path") != "/mcp":
            await self.deny(send, 404)
            return
        if scope.get("method") not in {"POST", "GET", "DELETE"}:
            await self.deny(send, 405)
            return
        hosts = values(b"host")
        if len(hosts) != 1 or hosts[0].decode("latin1").lower() not in ALLOWED_HOSTS:
            await self.deny(send, 421)
            return
        origins = values(b"origin")
        if len(origins) > 1 or (origins and origins[0].decode("latin1") not in ALLOWED_ORIGINS):
            await self.deny(send, 403)
            return
        assertions = values(b"cf-access-jwt-assertion")
        if len(assertions) != 1 or not 1 <= len(assertions[0]) <= 16384:
            await self.deny(send, 401)
            return
        try:
            token = assertions[0].decode("ascii")
            async with self._slots:
                allowed = await asyncio.to_thread(self.verify, token)
        except Exception:
            allowed = False
        if not allowed:
            await self.deny(send, 401)
            return
        await self.app(scope, receive, send)


def build_app():
    from mcp.server.fastmcp import FastMCP
    from mcp.server.transport_security import TransportSecuritySettings
    from mcp.types import ToolAnnotations

    from . import youtube_readonly as readonly

    config = AccessConfig.from_env()
    server = FastMCP(
        "cineforge-youtube-remote",
        host="127.0.0.1", port=8765,
        stateless_http=True, json_response=True,
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=sorted(ALLOWED_HOSTS),
            allowed_origins=sorted(ALLOWED_ORIGINS),
        ),
    )
    read_annotations = ToolAnnotations(readOnlyHint=True, destructiveHint=False)
    upload_enabled = _enabled("YOUTUBE_REMOTE_UPLOAD_ENABLED")
    # Only the service configuration can opt this lane into public posting.
    # A dotenv file loaded below must never enable it.
    public_enabled = (
        upload_enabled
        and os.environ.get("YOUTUBE_MCP_PUBLIC_UPLOAD_ENABLED") == "true"
        and os.environ.get("YOUTUBE_PUBLIC_POSTING_AUDITED") == "true"
    )
    running_release = os.environ.get("CINEFORGE_RELEASE_SHA", "").strip()
    from . import youtube_mcp_server as writer

    # Keep the release pin and the remote-upload opt-in tied to the service
    # environment, but load shared configuration for both startup paths.
    writer._load_secret_file()
    os.environ["YOUTUBE_PUBLIC_POSTING_AUDITED"] = "true" if public_enabled else "false"
    if upload_enabled:
        # The upload path still requires the exact, one-use owner signature.
        if not _enabled("YOUTUBE_PUBLISHING_ENABLED"):
            raise ValueError(
                "YOUTUBE_PUBLISHING_ENABLED must be explicitly enabled for the remote upload lane."
            )
        channel = os.environ.get("YOUTUBE_CHANNEL_ID", "").strip()
        if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel):
            raise ValueError("Configure the expected YouTube channel before enabling uploads.")
        for name in (
            "YOUTUBE_OAUTH_CLIENT_ID",
            "YOUTUBE_OAUTH_CLIENT_SECRET",
            "YOUTUBE_OAUTH_REFRESH_TOKEN",
        ):
            if not os.environ.get(name, "").strip():
                raise ValueError(
                    "Configure a dedicated YouTube upload OAuth grant outside the repository."
                )
        release = os.environ.get("YOUTUBE_APPROVED_RELEASE_SHA", "")
        if (
            not re.fullmatch(r"[a-f0-9]{40}", release)
            or not re.fullmatch(r"[a-f0-9]{40}", running_release)
            or release != running_release
        ):
            raise ValueError(
                "The approved release SHA must match the immutable running release SHA."
            )
        public_key = Path(
            os.environ.get("YOUTUBE_OWNER_APPROVAL_PUBLIC_KEY_FILE", "")
        ).expanduser()
        if not public_key.is_file() or public_key.is_symlink():
            raise ValueError("Install the owner approval public key outside the repository.")
        video_root = Path(
            os.environ.get("YOUTUBE_ALLOWED_VIDEO_DIR", "artifacts")
        ).expanduser().resolve()
        if not video_root.is_dir():
            raise ValueError("YOUTUBE_ALLOWED_VIDEO_DIR must be an existing protected directory.")
        # Require the pre-provisioned persistent ledger; never create it here.
        writer._ledger_path()
        read_refresh = os.environ.get("YOUTUBE_READ_OAUTH_REFRESH_TOKEN", "").strip()
        write_refresh = os.environ["YOUTUBE_OAUTH_REFRESH_TOKEN"].strip()
        if not read_refresh or read_refresh == write_refresh:
            raise ValueError("Use distinct OAuth grants for reading and uploading.")
        client, writer_channel, access_token = writer._configured_client()
        try:
            if writer_channel != channel or client.get_channel_info(access_token, channel).get(
                "channel_id"
            ) != channel:
                raise ValueError("Unexpected channel.")
        except Exception:
            # Do not include provider exception data (which might contain secrets).
            raise ValueError("Could not verify the writer OAuth channel at startup.") from None

    enabled = _enabled("YOUTUBE_EXTRA_READ_TOOLS_ENABLED")
    channel = os.environ.get("YOUTUBE_CHANNEL_ID", "").strip()
    if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel):
        raise ValueError("Configure the expected channel for the read-only origin.")
    for name in ("CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN"):
        if not os.environ.get("YOUTUBE_READ_OAUTH_" + name, "").strip():
            raise ValueError("Configure dedicated OAuth for the read-only origin.")

    @server.tool(annotations=read_annotations)
    def youtube_channel_info() -> dict:
        """Read the exact channel verified by the dedicated read-only grant."""
        return readonly.channel_info(channel)

    if enabled:
        @server.tool(annotations=read_annotations)
        def youtube_analytics(start_date: str, end_date: str) -> dict:
            """Read non-monetary statistics for the verified channel (YYYY-MM-DD)."""
            return readonly.analytics(channel, start_date, end_date)

        @server.tool(annotations=read_annotations)
        def youtube_popular_videos(region: str = "DO", limit: int = 10) -> dict:
            """Read the regional mostPopular chart; not a universal Shorts ranking."""
            return readonly.trends(channel, region, limit)

        @server.tool(annotations=read_annotations)
        def youtube_list_comments(video_id: str, limit: int = 10) -> dict:
            """Read comment threads on a video owned by the verified channel."""
            return readonly.comments(channel, video_id, limit)

        @server.tool(annotations=read_annotations)
        def youtube_list_playlists(limit: int = 10) -> dict:
            """Read the verified channel's playlists without changing them."""
            return readonly.playlists(channel, limit)
    if upload_enabled:
        from .youtube_mcp_server import upload_youtube_video
        server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True))(
            upload_youtube_video
        )
    return AccessGate(server.streamable_http_app(), AccessVerifier(config))


def main():
    import uvicorn
    # OAuth provider URLs and HTTP response diagnostics never belong in logs.
    logging.getLogger('googleapiclient').setLevel(logging.CRITICAL)
    logging.getLogger('urllib3').setLevel(logging.WARNING)
    uvicorn.run(build_app(), host="127.0.0.1", port=8765,
                proxy_headers=False, access_log=False, limit_concurrency=32)


if __name__ == "__main__":
    main()
