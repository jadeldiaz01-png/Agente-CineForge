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

The read rollout does not expose editorial mutations. The upload tool has a
separate, private-only staging guard; keep YOUTUBE_PUBLISHING_ENABLED off
until a separate, exact-video staging approval. The existing caller Boolean
human_approved is not accepted as evidence. The signed approval must match
the checked channel, release SHA, immutable copy bytes and SHA-256, title,
description, tag list, category, kids flag, QC and originality flags. It
expires after at most ten minutes, and its random 32-hex approval ID is also
the atomic, one-use idempotency key. One attempt (including unknown outcome)
is allowed per rolling 24 hours in this staging lane. Do not reset the
ledger or retry an uncertain upload until it has been reconciled.

Configure an out-of-band owner approver separate from MCP callers. Keep the
Ed25519 signing key away from the MCP process. The verifier reads only an
administrator-installed public PEM via YOUTUBE_OWNER_APPROVAL_PUBLIC_KEY_FILE,
pins YOUTUBE_APPROVED_RELEASE_SHA, and will not create or replace a missing
YOUTUBE_LEDGER_PATH. Before activation, initialize and protect a single
persistent ledger per staging channel and verify it survives restarts.
The signer must sign the canonical JSON bytes (sort_keys, ASCII serialization,
no extra separators or whitespace) with a reviewed action and exact visible
metadata. It must issue integer issued_at and expires_at UTC epoch seconds
and provide the standard base64 Ed25519 signature in owner_signature. Do not
allow MCP callers or untrusted file content to control the approver or ledger.

No public or unlisted posting is supported by this MCP draft, even if legacy
flags are set. Replying, moderating, deleting comments or changing lists is
outside the read rollout and needs a separate scope and approval mechanism.

Documentation:
- https://developers.google.com/youtube/analytics/reference/reports/query
- https://developers.google.com/youtube/data/reference/rest/v3/videos/list
- https://developers.google.com/youtube/data/reference/rest/v3/commentThreads/list
- https://developers.google.com/youtube/data/reference/rest/v3/playlists/list


## Protected production read origin (candidate)

Use `python -m meta_facebook_mcp_publisher.youtube_remote_access` behind the existing
Cloudflare Access application (loopback 8765). Never tunnel the generic MCP server.
The origin continues to validate the signed Access assertion, application audience
and owner identity for each HTTP request. The default catalog has only channel
info. With `YOUTUBE_EXTRA_READ_TOOLS_ENABLED=true`, the catalog has exactly five
read tools and channel info uses the dedicated read grant. There is no upload or
publish tool in either catalog, regardless of inherited publish flags.

Rollout checklist (no deploy or consent implied):

1. Use a **separate** OAuth grant with exactly `youtube.readonly` and
   `yt-analytics.readonly` and enable YouTube Data API v3 and YouTube Analytics
   API in its Google Cloud project. Verify refresh, exact scopes and exact
   channel before switching the production process. Do not use a write grant
   or place a credential in Git.
2. Prepare an isolated release and protected secret file; retain the original
   service configuration and version for rollback. Keep the Access policy and
   tunnel untouched. Verify the newly reviewed release SHA and CI before promotion.
3. Verify the origin rejects requests without an Access assertion. With the
   actual owner-authenticated connector, verify the five-tool allowlist, expected
   channel, Analytics, a regional popularity sample, comments where an owned
   video with comments is available, and playlists. Do not interpret a public
   chart as proof of Shorts virality.
4. Roll back if the origin, Cloudflare authentication, channel or required
   reads fail. Leave comments and playlists read-only and private upload isolated.
