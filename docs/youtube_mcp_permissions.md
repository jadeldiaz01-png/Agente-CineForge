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

The existing Cloudflare Access endpoint is the ChatGPT connector origin. Read
tools continue to use a dedicated read-only OAuth grant. Private upload is
available on the same MCP catalog only when both
`YOUTUBE_REMOTE_UPLOAD_ENABLED=true` and `YOUTUBE_PUBLISHING_ENABLED=true` are
set on the origin, with a separate upload OAuth grant and the exact reviewed
release SHA pinned. Passing unit tests with simulated API responses does not
certify live OAuth, Analytics, or upload behavior.
The service manager must inject `CINEFORGE_RELEASE_SHA` from the immutable
revision before loading the secret file; startup requires it to equal
`YOUTUBE_APPROVED_RELEASE_SHA`.

The connector exposes only private uploads; other editorial mutations remain
blocked. Keep both upload flags off until a separate, exact-video staging
approval. The existing caller Boolean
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


## Protected production YouTube MCP origin

Use `python -m meta_facebook_mcp_publisher.youtube_remote_access` behind the existing
Cloudflare Access application (loopback 8765). Never tunnel the generic MCP server.
The origin continues to validate the signed Access assertion, application audience
and owner identity for each HTTP request. The default catalog has only channel
info; `YOUTUBE_EXTRA_READ_TOOLS_ENABLED=true` adds four read-only tools.
`upload_youtube_video` is added to this same catalog only when both independent
upload flags are enabled and startup verifies the dedicated writer OAuth
configuration, channel pin, release pin, approval public key, protected video
directory and pre-created ledger. It is annotated as a destructive action. The
tool remains private-only and requires exact, one-use Ed25519 owner approval.
No public/unlisted publication, visibility mutation, comment mutation, or
playlist mutation is exposed.

Rollout checklist (no deploy or consent implied):

1. Use separate OAuth grants: read tools get `youtube.readonly` and
   `yt-analytics.readonly`; the upload lane gets only `youtube.upload` and the
   channel-read scope required to verify `mine=true`. Enable YouTube Data API v3
   and YouTube Analytics API in their owner-authorized Google Cloud project.
   Verify refresh, exact scopes and exact channel before switching production.
   Never put credentials in Git.
2. Prepare an isolated release and protected secret file; retain the original
   service configuration and version for rollback. Keep the Access policy and
   tunnel untouched. Verify the newly reviewed release SHA and CI before promotion.
3. Verify the origin rejects requests without an Access assertion. With the
   owner-authenticated connector, verify the read catalog and expected channel.
   Keep upload flags off until its exact release SHA, staged file, persistent
   ledger, key, and approval have passed private staging. Then refresh the same
   connector and verify `upload_youtube_video` appears with destructive
   annotation; make no live upload as a readiness probe.
4. Roll back by disabling `YOUTUBE_REMOTE_UPLOAD_ENABLED` if origin,
   authentication, channel, or read checks fail. Reconcile every upload with an
   uncertain result before another attempt. Public posting remains blocked.

A successful insert response is not a verified upload. The writer checks the
exact returned video ID in YouTube Data API, requires the expected channel,
private visibility and no scheduled publication, and only then records
`CONFIRMED`. If verification fails or times out, the result remains `UNKNOWN`
and blocks further uploads for that channel until an operator reconciles it.
Do not reset or replace the ledger to resume uploads.
