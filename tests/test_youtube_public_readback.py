from unittest.mock import Mock

import pytest

from meta_facebook_mcp_publisher.models import Platform, PlatformPublishRequest
from meta_facebook_mcp_publisher.platform_clients import YouTubeClient


@pytest.mark.parametrize("visibility,other_channel,provider_error,ok", [
    ("public", False, False, True),
    ("private", False, False, False),
    ("public", True, False, False),
    ("public", False, True, False),
])
def test_public_upload_confirms_exact_provider_state(tmp_path, monkeypatch, visibility, other_channel,
                                                     provider_error, ok):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"fixture")
    channel = "UC" + "a" * 22
    video_id = "a" * 11
    provider = Mock()
    videos = provider.videos.return_value
    videos.insert.return_value.next_chunk.return_value = (None, {"id": video_id})
    videos.list.return_value.execute.return_value = {"items": [{"id": video_id,
        "snippet": {"channelId": "other" if other_channel else channel},
        "status": {"privacyStatus": visibility}}]}
    if provider_error:
        videos.list.return_value.execute.side_effect = TimeoutError()
    adapter = YouTubeClient()
    monkeypatch.setattr(adapter, "_service", lambda _: provider)
    monkeypatch.setattr(adapter, "get_channel_info", lambda *_: {"channel_id": channel})
    result = adapter.publish_video(PlatformPublishRequest(
        platform=Platform.YOUTUBE, video_path=clip, caption="Test",
        idempotency_key="a" * 32, access_token="fixture-only", account_id=channel,
        publishing_enabled=True, human_approved=True, originality_reviewed=True,
        video_qc_passed=True, public_posting_audited=True, metadata={"privacy_status": "public"}))
    assert result.ok is ok
    assert result.status == ("CONFIRMED" if ok else "UNKNOWN")
    assert result.remote_id == video_id
    videos.insert.assert_called_once()
    assert videos.insert.call_args.kwargs["body"]["status"]["privacyStatus"] == "public"
    videos.list.assert_called_once()
