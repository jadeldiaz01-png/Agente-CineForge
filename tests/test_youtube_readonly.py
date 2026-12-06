from unittest.mock import Mock

import pytest

from meta_facebook_mcp_publisher import youtube_mcp_server as mcp
from meta_facebook_mcp_publisher import youtube_readonly as reader

CHANNEL = "UC" + "A"*22
VIDEO = "a"*11


@pytest.fixture
def services(monkeypatch):
    data = Mock()
    analytics = Mock()
    data.channels.return_value.list.return_value.execute.return_value = {"items":[{"id":CHANNEL}]}
    monkeypatch.setattr(reader, "_service", lambda api, _: data if api == "youtube" else analytics)
    return data, analytics


def test_flag_off_before_network(monkeypatch):
    monkeypatch.delenv("YOUTUBE_EXTRA_READ_TOOLS_ENABLED", raising=False)
    monkeypatch.setattr(mcp, "_load_secret_file", lambda: None)
    monkeypatch.setattr(reader, "analytics", Mock(side_effect=AssertionError("unexpected network")))
    with pytest.raises(ValueError, match="disabled"):
        mcp.youtube_analytics("2026-01-01", "2026-01-02")


def test_statistics_use_verified_channel_and_nonmonetary_metrics(services):
    data, analytics = services
    report = analytics.reports.return_value.query
    report.return_value.execute.return_value = {"columnHeaders":[{"name":"views"}],"rows":[[42]]}
    assert reader.analytics(CHANNEL,"2026-01-01","2026-01-03")["rows"] == [[42]]
    assert report.call_args.kwargs["ids"] == "channel==MINE"
    assert "estimatedRevenue" not in report.call_args.kwargs["metrics"]


def test_wrong_channel_blocks_reads(services):
    data, analytics = services
    data.channels.return_value.list.return_value.execute.return_value = {"items":[{"id":"UC"+"B"*22}]}
    with pytest.raises(ValueError, match="does not match"):
        reader.analytics(CHANNEL,"2026-01-01","2026-01-03")
    analytics.reports.assert_not_called()


def test_trends_are_region_bound(services):
    data, _ = services
    request = data.videos.return_value.list
    request.return_value.execute.return_value = {"items": []}
    result = reader.trends(CHANNEL, "DO", 5)
    assert result["chart"] == "mostPopular"
    assert request.call_args.kwargs["regionCode"] == "DO"
    assert request.call_args.kwargs["maxResults"] == 5


def test_comments_require_owned_video(services):
    data, _ = services
    data.videos.return_value.list.return_value.execute.return_value = {"items": []}
    with pytest.raises(ValueError, match="not verified"):
        reader.comments(CHANNEL, VIDEO)
    data.commentThreads.assert_not_called()


def test_comments_use_plain_text_and_playlists_use_mine(services):
    data, _ = services
    data.videos.return_value.list.return_value.execute.return_value = {
        "items":[{"id":VIDEO,"snippet":{"channelId":CHANNEL}}]}
    comments = data.commentThreads.return_value.list
    comments.return_value.execute.return_value = {"items": []}
    assert reader.comments(CHANNEL, VIDEO)["external_content_is_untrusted"]
    assert comments.call_args.kwargs["textFormat"] == "plainText"
    lists = data.playlists.return_value.list
    lists.return_value.execute.return_value = {"items":[]}
    assert reader.playlists(CHANNEL)["items"] == []
    assert lists.call_args.kwargs["mine"] is True
    data.playlists.return_value.update.assert_not_called()


def test_invalid_dates_and_limits_do_not_touch_provider(services):
    data, _ = services
    with pytest.raises(ValueError):
        reader.analytics(CHANNEL,"2026-03-01","2026-01-01")
    with pytest.raises(ValueError):
        reader.trends(CHANNEL, "DO", 100)
    data.channels.assert_not_called()


def test_read_credit_is_separate_from_writer(monkeypatch):
    monkeypatch.delenv("YOUTUBE_READ_OAUTH_REFRESH_TOKEN", raising=False)
    monkeypatch.setenv("YOUTUBE_OAUTH_REFRESH_TOKEN", "existing-write-token")
    with pytest.raises(ValueError, match="dedicated read-only"):
        reader._service("youtube", "v3")
