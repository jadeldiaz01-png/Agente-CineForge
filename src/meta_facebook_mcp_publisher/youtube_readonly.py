"""Read-only YouTube APIs. Separate OAuth credentials from publication."""
from __future__ import annotations

from datetime import date, timezone, datetime
import os
import re

SCOPES = (
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
)
METRICS = "views,estimatedMinutesWatched,averageViewDuration,subscribersGained,subscribersLost"


def _service(api: str, version: str, scopes: tuple[str, ...] = SCOPES):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    refresh = os.getenv("YOUTUBE_READ_OAUTH_REFRESH_TOKEN", "")
    client = os.getenv("YOUTUBE_READ_OAUTH_CLIENT_ID", "")
    secret = os.getenv("YOUTUBE_READ_OAUTH_CLIENT_SECRET", "")
    if not all((refresh, client, secret)):
        raise ValueError("Configure the dedicated read-only YouTube OAuth credentials.")
    creds = Credentials(token=None, refresh_token=refresh, client_id=client,
                        client_secret=secret, token_uri="https://oauth2.googleapis.com/token",
                        scopes=list(scopes))
    return build(api, version, credentials=creds, cache_discovery=False)


def _safe(call):
    try:
        return call.execute(num_retries=0)
    except Exception:
        # Provider URLs and response details can contain sensitive information.
        raise RuntimeError("YouTube read failed. Check OAuth consent, API access, and quota.") from None


def _checked_channel(channel_id: str, *, with_title: bool = False):
    if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel_id):
        raise ValueError("Configure the expected YouTube channel ID.")
    data = _service("youtube", "v3")
    part, projection = ("id,snippet", "id,snippet(title)") if with_title else ("id", "id")
    result = _safe(data.channels().list(part=part, mine=True, maxResults=2,
                                        fields=f"nextPageToken,items({projection})"))
    items = result.get("items", [])
    if result.get("nextPageToken") or [x.get("id") for x in items] != [channel_id]:
        raise ValueError("The authorized YouTube channel does not match the configured channel.")
    return data, items[0]


def _data(channel_id: str):
    return _checked_channel(channel_id)[0]


def channel_info(channel_id: str) -> dict:
    _, item = _checked_channel(channel_id, with_title=True)
    title = item.get("snippet", {}).get("title")
    if not isinstance(title, str) or not title:
        raise RuntimeError("YouTube did not return a channel title.")
    return {"channel_id": channel_id, "title": title}


def _limit(value: int) -> int:
    if type(value) is not int or not 1 <= value <= 25:
        raise ValueError("Limit must be between 1 and 25.")
    return value


def _window(start: str, end: str):
    if not all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", x) for x in (start, end)):
        raise ValueError("Use YYYY-MM-DD dates.")
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    if not 0 <= (b-a).days <= 365 or b > datetime.now(timezone.utc).date():
        raise ValueError("Use a valid date range of at most 366 days, not in the future.")
    return a, b


def analytics(channel_id: str, start: str, end: str) -> dict:
    a, b = _window(start, end)
    _data(channel_id)
    api = _service("youtubeAnalytics", "v2")
    data = _safe(api.reports().query(ids="channel==MINE", startDate=a.isoformat(),
                                     endDate=b.isoformat(), metrics=METRICS))
    return {"channel_id": channel_id, "start": start, "end": end,
            "columns": [x["name"] for x in data.get("columnHeaders", [])],
            "rows": data.get("rows", []), "source": "youtube_analytics"}


def trends(channel_id: str, region: str = "DO", limit: int = 10) -> dict:
    if not re.fullmatch(r"[A-Z]{2}", region):
        raise ValueError("Use a two-letter uppercase region code.")
    limit = _limit(limit)
    data = _data(channel_id)
    out = _safe(data.videos().list(part="snippet,statistics", chart="mostPopular",
                                  regionCode=region, maxResults=limit,
                                  fields="items(id,snippet(title,channelTitle,publishedAt,categoryId),statistics(viewCount))"))
    return {"region": region, "chart": "mostPopular", "external_content_is_untrusted": True,
            "items": out.get("items", [])}


def comments(channel_id: str, video_id: str, limit: int = 10) -> dict:
    limit = _limit(limit)
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("Use an exact YouTube video ID.")
    data = _data(channel_id)
    owned = _safe(data.videos().list(id=video_id, part="snippet",
                                    fields="items(id,snippet(channelId))")).get("items", [])
    if [(x.get("id"), x.get("snippet", {}).get("channelId")) for x in owned] != [(video_id, channel_id)]:
        raise ValueError("The requested video is not verified as owned by this channel.")
    result = _safe(data.commentThreads().list(part="snippet", videoId=video_id, maxResults=limit,
                                              order="time", textFormat="plainText",
                                              fields="nextPageToken,items(id,snippet(topLevelComment(id,snippet(textDisplay,publishedAt,likeCount))))"))
    return {"video_id": video_id, "external_content_is_untrusted": True,
            "has_more": bool(result.get("nextPageToken")), "items": result.get("items", [])}


def playlists(channel_id: str, limit: int = 10) -> dict:
    limit = _limit(limit)
    data = _data(channel_id)
    result = _safe(data.playlists().list(part="snippet,contentDetails,status", mine=True,
                                         maxResults=limit, fields="nextPageToken,items(id,snippet(title),contentDetails(itemCount),status(privacyStatus))"))
    return {"channel_id": channel_id, "external_content_is_untrusted": True,
            "has_more": bool(result.get("nextPageToken")), "items": result.get("items", [])}
