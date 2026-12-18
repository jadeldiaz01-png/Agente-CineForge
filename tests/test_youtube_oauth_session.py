"""Writer OAuth lifecycle regression: real adapter, simulated HTTP, no provider."""
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from meta_facebook_mcp_publisher import youtube_mcp_server as mcp
from test_youtube_approval import CHAN, attempt, invoke


@pytest.mark.parametrize("correct_channel", [True, False])
def test_one_writer_oauth_session_checks_channel_before_reserving(
    attempt, monkeypatch, tmp_path, correct_channel,
):
    google_auth = pytest.importorskip("google.oauth2.credentials")
    discovery = pytest.importorskip("googleapiclient.discovery")
    events = []
    service = Mock()

    def refresh(credentials, request):
        events.append("refresh")
        credentials.token = "fixture-token"
        credentials.expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=30)

    def build(api, version, *, credentials, cache_discovery):
        events.append("service")
        def authenticated(result, name):
            if not credentials.valid:
                credentials.refresh(None)
            events.append(name)
            return result
        service.channels.return_value.list.return_value.execute.side_effect = (
            lambda: authenticated({"items": [{"id": CHAN if correct_channel else "wrong",
                                               "snippet": {"title": "fixture"}}]}, "channel")
        )
        v = service.videos.return_value
        v.insert.return_value.next_chunk.side_effect = (
            lambda: authenticated((None, {"id": "v" * 11}), "insert")
        )
        v.list.return_value.execute.side_effect = (
            lambda: authenticated({"items": [{"id": "v" * 11, "snippet": {"channelId": CHAN},
                                               "status": {"privacyStatus": "public"}}]}, "readback")
        )
        return service

    monkeypatch.setattr(google_auth.Credentials, "refresh", refresh)
    monkeypatch.setattr(discovery, "build", build)
    for k, v in {
        "YOUTUBE_OAUTH_REFRESH_TOKEN": "fixture-renewal",
        "YOUTUBE_OAUTH_CLIENT_ID": "fixture-client",
        "YOUTUBE_OAUTH_CLIENT_SECRET": "fixture-secret",
        "YOUTUBE_MCP_PUBLIC_UPLOAD_ENABLED": "true",
        "YOUTUBE_PUBLIC_POSTING_AUDITED": "true",
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(mcp, "_configured_client", lambda: (mcp.YouTubeClient(), CHAN, ""))
    reserve = mcp._reserve_attempt
    def tracked_reserve(*args):
        events.append("reserve")
        return reserve(*args)
    monkeypatch.setattr(mcp, "_reserve_attempt", tracked_reserve)
    attempt[1].update(action="youtube.public_upload", privacy_status="public")
    result = invoke(attempt, privacy_status="public")
    if correct_channel:
        assert result["ok"], result
        assert events == ["refresh", "service", "channel", "reserve", "insert", "readback"]
        service.videos.return_value.insert.assert_called_once()
    else:
        assert not result["ok"]
        assert events == ["refresh", "service", "channel"]
        assert (tmp_path / "local.db").stat().st_size == 0
        service.videos.return_value.insert.assert_not_called()
