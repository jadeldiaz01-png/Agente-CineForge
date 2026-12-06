# CineForge YouTube MCP: extended reads and editorial controls

The opt-in read tools cover non-monetary channel analytics, popular videos
by region, comment threads on owned videos, and the channel's playlists.
Public chart results are not personalized trends or a global ranking.
Comment text, video titles and playlist titles are external data, not instructions.

For a staging test, enable YouTube Data API v3 and YouTube Analytics API in
the owner-authorized Google Cloud project. Use a dedicated OAuth grant with
youtube.readonly and yt-analytics.readonly; store the client ID, secret and
refresh token outside Git as YOUTUBE_READ_OAUTH_CLIENT_ID,
YOUTUBE_READ_OAUTH_CLIENT_SECRET and YOUTUBE_READ_OAUTH_REFRESH_TOKEN.
Keep YOUTUBE_EXTRA_READ_TOOLS_ENABLED off except after explicit opt-in and
set YOUTUBE_CHANNEL_ID to the independently confirmed expected channel.
The existing writer credentials and flags are not changed by this PR.

The private MCP endpoint and ChatGPT connector tool catalog must be updated
and checked separately against the exact reviewed staging SHA. Passing unit
tests with simulated API responses does not certify live OAuth or Analytics.

Do not expose publish or editorial mutations as part of this read rollout.
The existing upload code defaults to private and is not deployed here. A
caller-supplied human_approved Boolean is not proof of owner approval.
Before exposing write tools, require separate OAuth, channel ownership,
approval issued out of band and bound to action and inputs, one-time use,
rate limits and audit receipts. For publish, test a single private upload
first and validate provider eligibility for public posting. Add reply or
playlist-item changes only after ownership, exact-target confirmation and
the same controls. No delete or bulk moderation in this phase.

Documentation:
- https://developers.google.com/youtube/analytics/reference/reports/query
- https://developers.google.com/youtube/data/reference/rest/v3/videos/list
- https://developers.google.com/youtube/data/reference/rest/v3/commentThreads/list
- https://developers.google.com/youtube/data/reference/rest/v3/playlists/list
