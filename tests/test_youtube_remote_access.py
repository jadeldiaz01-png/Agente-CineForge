import asyncio
import json
import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from meta_facebook_mcp_publisher.youtube_remote_access import (
    PUBLIC_HOST,
    AccessConfig,
    AccessGate,
    AccessVerifier,
)

ISSUER = "https://example.cloudflareaccess.com"
AUD = "a" * 64
EMAIL = "owner@example.com"


@pytest.fixture
def keys():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    verifier = AccessVerifier(AccessConfig(ISSUER, AUD, EMAIL))
    verifier.keys = SimpleNamespace(
        get_signing_key_from_jwt=lambda _: SimpleNamespace(key=private.public_key())
    )
    return private, other, verifier


def token(private, **overrides):
    now = int(time.time())
    claims = dict(iss=ISSUER, aud=[AUD], sub="owner-id", email=EMAIL,
                  type="app", iat=now-10, exp=now+120)
    claims.update(overrides)
    return jwt.encode(claims, private, algorithm="RS256", headers={"kid": "test"})


def test_verifier_valid_and_forged(keys):
    private, other, verify = keys
    assert verify(token(private))
    assert not verify(token(other))
    assert not verify("not-a-token")
    assert not verify(jwt.encode({"iss": ISSUER}, "a" * 32, algorithm="HS256"))


@pytest.mark.parametrize("override", [
    {"iss": "https://evil.example"},
    {"aud": ["wrong"]},
    {"email": "intruder@example.com"},
    {"type": "org"},
    {"sub": ""},
    {"exp": 1},
    {"iat": 4102444800},
    {"nbf": 4102444800},
])
def test_verifier_claims(keys, override):
    private, _, verify = keys
    assert not verify(token(private, **override))


def test_jwks_failure_denies(keys):
    private, _, verify = keys
    def fail(_):
        raise OSError("JWKS unavailable")
    verify.keys = SimpleNamespace(get_signing_key_from_jwt=fail)
    assert not verify(token(private))


def test_config(monkeypatch):
    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", ISSUER)
    monkeypatch.setenv("CF_ACCESS_AUD", AUD)
    monkeypatch.setenv("CF_ACCESS_OWNER_EMAIL", EMAIL)
    assert AccessConfig.from_env() == AccessConfig(ISSUER, AUD, EMAIL)
    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", "evil.example")
    with pytest.raises(ValueError):
        AccessConfig.from_env()


def request(headers, method="POST", path="/mcp", verifier=lambda assertion: assertion == "valid"):
    forwarded = []
    sent = []

    async def app(scope, receive, send):
        forwarded.append(True)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"OK"})

    async def send(message):
        sent.append(message)

    async def receive():
        raise AssertionError("Gate must not read request body")

    gate = AccessGate(app, verifier)
    asyncio.run(gate({"type": "http", "method": method, "path": path,
                      "headers": headers}, receive, send))
    return sent[0]["status"], bool(forwarded)


HOST = (b"host", PUBLIC_HOST.encode())
ASSERTION = (b"cf-access-jwt-assertion", b"valid")


@pytest.mark.parametrize("method", ["POST", "GET", "DELETE"])
def test_all_methods_require_assertion(method):
    assert request([HOST], method) == (401, False)
    assert request([HOST, ASSERTION], method) == (200, True)


@pytest.mark.parametrize("headers,status", [
    ([HOST, (b"authorization", b"Bearer valid")], 401),
    ([HOST, (b"cf-access-jwt-assertion", b"invalid")], 401),
    ([HOST, ASSERTION, ASSERTION], 401),
    ([(b"host", b"evil.example"), ASSERTION], 421),
    ([HOST, HOST, ASSERTION], 421),
    ([HOST, (b"origin", b"https://evil.example"), ASSERTION], 403),
])
def test_gate_denies(headers, status):
    assert request(headers) == (status, False)


def test_unknown_route_and_method():
    assert request([HOST, ASSERTION], path="/admin") == (404, False)
    assert request([HOST, ASSERTION], method="PUT") == (405, False)


@pytest.mark.parametrize("expanded", [False, True])
def test_real_mcp_asgi_read_only(monkeypatch, expanded):
    from meta_facebook_mcp_publisher import youtube_readonly
    from meta_facebook_mcp_publisher.youtube_remote_access import build_app
    from starlette.testclient import TestClient

    def youtube_channel_info(channel_id) -> dict:
        return {"channel_id": channel_id, "title": "Fixture"}

    monkeypatch.setattr(
        AccessVerifier, "__call__", lambda self, assertion: assertion == "verified-test-token"
    )
    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", ISSUER)
    monkeypatch.setenv("CF_ACCESS_AUD", AUD)
    monkeypatch.setenv("CF_ACCESS_OWNER_EMAIL", EMAIL)
    monkeypatch.setenv("YOUTUBE_EXTRA_READ_TOOLS_ENABLED", str(expanded).lower())
    monkeypatch.setenv("YOUTUBE_REMOTE_UPLOAD_ENABLED", "false")
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", "UC" + "z" * 22)
    monkeypatch.setenv("YOUTUBE_PUBLISHING_ENABLED", "true")
    for suffix in ("CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN"):
        monkeypatch.setenv("YOUTUBE_READ_OAUTH_" + suffix, "fake-fixture")
    monkeypatch.setattr(youtube_readonly, "channel_info", youtube_channel_info)
    monkeypatch.setattr(youtube_readonly, "trends", lambda channel_id, region, limit:
                        {"channel_id": channel_id, "region": region, "limit": limit})
    headers = {"Accept": "application/json, text/event-stream",
               "Cf-Access-Jwt-Assertion": "verified-test-token",
               "MCP-Protocol-Version": "2025-03-26"}

    def message(method, params=None):
        return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}

    with TestClient(build_app(), base_url="https://" + PUBLIC_HOST) as client:
        init = message("initialize", {"protocolVersion": "2025-03-26",
                       "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}})
        no_auth = client.post("/mcp", json=init, headers={"Accept": headers["Accept"]})
        assert no_auth.status_code == 401
        response = client.post("/mcp", json=init, headers=headers)
        assert response.status_code == 200
        assert response.json()["result"]["serverInfo"]["name"] == "cineforge-youtube-remote"
        response = client.post("/mcp", json=message("tools/list"), headers=headers)
        assert response.status_code == 200
        tools = response.json()["result"]["tools"]
        expected = {"youtube_channel_info"}
        if expanded:
            expected |= {
                "youtube_analytics", "youtube_popular_videos",
                "youtube_list_comments", "youtube_list_playlists",
            }
        assert {t["name"] for t in tools} == expected
        assert all(
            t["annotations"]["readOnlyHint"] and not t["annotations"]["destructiveHint"]
            for t in tools
        )
        assert client.post("/mcp", json=message("tools/list"),
                           headers={"Accept": headers["Accept"]}).status_code == 401
        if expanded:
            trends = message("tools/call", {
                "name": "youtube_popular_videos", "arguments": {"region": "DO", "limit": 3}
            })
            assert client.post("/mcp", json=trends,
                               headers={"Accept": headers["Accept"]}).status_code == 401
            result = client.post("/mcp", json=trends, headers=headers).json()["result"]
            assert not result.get("isError"), result
            data = result.get("structuredContent")
            if data is None:
                data = json.loads(result["content"][0]["text"])
            assert data == {"channel_id": "UC" + "z" * 22, "region": "DO", "limit": 3}
        channel_info = message("tools/call", {
            "name": "youtube_channel_info", "arguments": {}
        })
        response = client.post("/mcp", json=channel_info, headers=headers)
        assert response.status_code == 200
        assert not response.json()["result"].get("isError", False)
        assert "UC" + "z" * 22 in str(response.json()["result"])
        upload = message("tools/call", {"name": "upload_youtube_video", "arguments": {}})
        response = client.post("/mcp", json=upload, headers=headers)
        assert response.status_code == 200
        assert response.json().get("error") or response.json()["result"].get("isError")


@pytest.mark.parametrize(("grant", "public_flag", "audit_flag"), [
    ("match", False, False),
    ("match", False, True),
    ("match", True, False),
    ("match", True, True),
    ("wrong_channel", False, False),
    ("unavailable", False, False),
])
def test_remote_upload_is_opt_in_and_owner_gated(monkeypatch, tmp_path, grant, public_flag, audit_flag):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from meta_facebook_mcp_publisher import youtube_mcp_server, youtube_readonly
    from meta_facebook_mcp_publisher.youtube_remote_access import build_app
    from starlette.testclient import TestClient

    channel = "UC" + "z" * 22
    monkeypatch.setattr(
        AccessVerifier, "__call__", lambda self, assertion: assertion == "verified-test-token"
    )
    monkeypatch.setattr(youtube_mcp_server, "_load_secret_file", lambda: None)
    def writer_channel_info(token, expected):
        assert token == "" and expected == channel
        if grant == "unavailable":
            raise RuntimeError("internal provider detail")
        return {"channel_id": channel if grant == "match" else "UC" + "x" * 22}
    writer = SimpleNamespace(get_channel_info=writer_channel_info)
    monkeypatch.setattr(youtube_mcp_server, "_configured_client", lambda: (writer, channel, ""))
    monkeypatch.setattr(
        youtube_readonly, "channel_info", lambda channel_id: {"channel_id": channel_id}
    )
    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", ISSUER)
    monkeypatch.setenv("CF_ACCESS_AUD", AUD)
    monkeypatch.setenv("CF_ACCESS_OWNER_EMAIL", EMAIL)
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", channel)
    monkeypatch.setenv("YOUTUBE_EXTRA_READ_TOOLS_ENABLED", "false")
    monkeypatch.setenv("YOUTUBE_REMOTE_UPLOAD_ENABLED", "true")
    monkeypatch.setenv("YOUTUBE_PUBLISHING_ENABLED", "true")
    monkeypatch.setenv("YOUTUBE_MCP_PUBLIC_UPLOAD_ENABLED", "true" if public_flag else "false")
    monkeypatch.setenv("YOUTUBE_PUBLIC_POSTING_AUDITED", "true" if audit_flag else "false")
    for suffix in ("CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN"):
        monkeypatch.setenv("YOUTUBE_READ_OAUTH_" + suffix, "fixture-read-" + suffix)
    monkeypatch.setenv("YOUTUBE_OAUTH_CLIENT_ID", "fixture-client")
    monkeypatch.setenv("YOUTUBE_OAUTH_CLIENT_SECRET", "fixture-secret")
    monkeypatch.setenv("YOUTUBE_OAUTH_REFRESH_TOKEN", "fixture-refresh")
    monkeypatch.setenv("YOUTUBE_APPROVED_RELEASE_SHA", "a" * 40)
    monkeypatch.setenv("CINEFORGE_RELEASE_SHA", "a" * 40)
    public_key = tmp_path / "owner.pem"
    private = Ed25519PrivateKey.generate()
    public_key.write_bytes(
        private.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    )
    monkeypatch.setenv("YOUTUBE_OWNER_APPROVAL_PUBLIC_KEY_FILE", str(public_key))
    monkeypatch.setenv("YOUTUBE_ALLOWED_VIDEO_DIR", str(tmp_path))
    ledger = tmp_path / "ledger.db"
    ledger.touch()
    monkeypatch.setenv("YOUTUBE_LEDGER_PATH", str(ledger))

    headers = {"Accept": "application/json, text/event-stream",
               "Cf-Access-Jwt-Assertion": "verified-test-token",
               "MCP-Protocol-Version": "2025-03-26"}
    def message(method, params=None):
        return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}

    if grant != "match":
        with pytest.raises(ValueError, match="verify the writer OAuth channel"):
            build_app()
        return

    with TestClient(build_app(), base_url="https://" + PUBLIC_HOST) as client:
        init = message("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                      "clientInfo": {"name": "test", "version": "1"}})
        assert client.post("/mcp", json=init, headers=headers).status_code == 200
        tool_list = client.post("/mcp", json=message("tools/list"), headers=headers)
        tools = tool_list.json()["result"]["tools"]
        upload = next(tool for tool in tools if tool["name"] == "upload_youtube_video")
        assert upload["annotations"]["readOnlyHint"] is False
        assert upload["annotations"]["destructiveHint"] is True
        blocked = message("tools/call", {"name": "upload_youtube_video", "arguments": {
            "video_path": "clip.mp4", "title": "Reviewed", "description": "Draft",
            "made_for_kids": False, "video_qc_passed": True, "originality_reviewed": True,
            "idempotency_key": "a" * 32}})
        result = client.post("/mcp", json=blocked, headers=headers).json()["result"]
        assert result["isError"] is True
        assert "signed owner approval" in str(result)
        blocked["params"]["arguments"]["privacy_status"] = "public"
        public_result = client.post("/mcp", json=blocked, headers=headers).json()["result"]
        assert public_result["isError"] is True
        expected = "signed owner approval" if public_flag and audit_flag else "only supports private"
        assert expected in str(public_result)


def test_remote_upload_enablement_fails_closed(monkeypatch, tmp_path):
    from meta_facebook_mcp_publisher.youtube_remote_access import build_app

    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", ISSUER)
    monkeypatch.setenv("CF_ACCESS_AUD", AUD)
    monkeypatch.setenv("CF_ACCESS_OWNER_EMAIL", EMAIL)
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", "UC" + "z" * 22)
    monkeypatch.setenv("YOUTUBE_REMOTE_UPLOAD_ENABLED", "true")
    monkeypatch.setenv("YOUTUBE_PUBLISHING_ENABLED", "true")
    monkeypatch.setenv("YOUTUBE_APPROVED_RELEASE_SHA", "a" * 40)
    monkeypatch.setenv("CINEFORGE_RELEASE_SHA", "a" * 40)
    monkeypatch.setenv("YOUTUBE_ALLOWED_VIDEO_DIR", str(tmp_path))
    monkeypatch.delenv("YOUTUBE_OAUTH_REFRESH_TOKEN", raising=False)
    with pytest.raises(ValueError, match="dedicated YouTube upload OAuth"):
        build_app()


def test_expanded_origin_requires_dedicated_credentials(monkeypatch):
    from meta_facebook_mcp_publisher.youtube_remote_access import build_app

    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", ISSUER)
    monkeypatch.setenv("CF_ACCESS_AUD", AUD)
    monkeypatch.setenv("CF_ACCESS_OWNER_EMAIL", EMAIL)
    monkeypatch.setenv("YOUTUBE_EXTRA_READ_TOOLS_ENABLED", "true")
    monkeypatch.setenv("YOUTUBE_CHANNEL_ID", "UC" + "z" * 22)
    monkeypatch.setenv("YOUTUBE_OAUTH_REFRESH_TOKEN", "not-a-read-grant")
    monkeypatch.delenv("YOUTUBE_READ_OAUTH_REFRESH_TOKEN", raising=False)
    with pytest.raises(ValueError, match="dedicated OAuth"):
        build_app()


def test_read_only_origin_loads_config_from_file(monkeypatch, tmp_path):
    from meta_facebook_mcp_publisher import youtube_mcp_server as writer
    from meta_facebook_mcp_publisher.youtube_remote_access import build_app

    for k in ("YOUTUBE_CHANNEL_ID", "YOUTUBE_READ_OAUTH_CLIENT_ID",
              "YOUTUBE_READ_OAUTH_CLIENT_SECRET", "YOUTUBE_READ_OAUTH_REFRESH_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", ISSUER)
    monkeypatch.setenv("CF_ACCESS_AUD", AUD)
    monkeypatch.setenv("CF_ACCESS_OWNER_EMAIL", EMAIL)
    monkeypatch.setenv("YOUTUBE_REMOTE_UPLOAD_ENABLED", "false")
    monkeypatch.setattr(writer, "_env_file_loaded", False)
    cfg = tmp_path / "reader.env"
    cfg.write_text("YOUTUBE_CHANNEL_ID=UC" + "z" * 22 + chr(10) +
                   "YOUTUBE_READ_OAUTH_CLIENT_ID=fixture-client" + chr(10) +
                   "YOUTUBE_READ_OAUTH_CLIENT_SECRET=fixture-secret" + chr(10) +
                   "YOUTUBE_READ_OAUTH_REFRESH_TOKEN=fixture-refresh" + chr(10))
    monkeypatch.setenv("YOUTUBE_ENV_FILE", str(cfg))
    assert build_app() is not None
