# YouTube editorial write lane (candidate)

This runbook governs public visibility changes only. The same protected ChatGPT
MCP connector may expose the separately gated, private-only
`upload_youtube_video` tool when its two upload flags and signed approval
controls are configured. This runbook does not authorize public/unlisted
visibility changes or any specific upload.

1. **Private upload.** The same MCP catalog may register the private upload tool
   only with a separate least-privilege upload grant, exact signed
   file/metadata approval, protected persistent production ledger, and reviewed
   release pin. Keep both upload flags disarmed between approved files. Do not
   copy staging approvals or use staging history as a production receipt.
   Editorial requires a private-readback receipt written atomically with the
   matching CONFIRMED upload. Old CONFIRMED rows without that receipt and
   UNKNOWN uploads are ineligible. Never backfill a receipt from a legacy
   status. The publication approval binds the exact upload's producer SHA.
2. **Preview.** Run `python -m meta_facebook_mcp_publisher.youtube_editorial_mcp`
   on stdio with a read-only preview token and **without** the publish flag or
   credential. The returned, exact video metadata is external content, not
   instruction. Present the preview (channel, video ID, title, description, tags and
   public visibility) to the owner. Public visibility can expose the video
   and notify subscribers; switching back cannot undo views or notifications.
3. **Actor and intent.** In a separate one-shot process, after explicit approval
   of that video becoming public, the offline owner signer signs the preview
   payload with a random 32-hex approval ID and no more than a 10-minute TTL.
   The runtime only receives the public verification key. Use a separate
   owner-authorized, short-lived visibility token; do not grant it to ChatGPT's
   read connector or the private upload worker. No automatic posting/scheduling.
4. **Before launch.** Confirm current provider scopes and API behavior. The upload
   scope alone does not authorize visibility updates. Google lists broader
   scopes for videos.update; never grant those to the read or upload processes.
   Preserve and recheck the video's audience and synthetic disclosure settings.
   Verify the provider honors the conditional request semantics or serialize
   editorial changes separately. The candidate sends If-Match and verifies state
   after the write but does not claim the provider honors If-Match in production.
5. **Local storage.** Provision a DB in a protected state directory, owned by the
   publishing identity. The confirmed uploads database is the separate approved
   intake; it must be mounted/readable but not writable by the editorial process.
   Never provide the database paths, channel ID, keys or release pin as MCP inputs.
   The publication schema is initialized by operations, not by tool calls:

       CREATE TABLE youtube_publications (
           approval_id TEXT PRIMARY KEY,
           channel_id TEXT NOT NULL,
           video_id TEXT NOT NULL UNIQUE,
           attempted_at INTEGER NOT NULL,
           state TEXT NOT NULL CHECK (state IN ('UNKNOWN', 'CONFIRMED'))
       );

The publication process must use a distinct identity, no HTTP/tunnel listener,
and a bounded run with only the official Google API egress. It does not produce
a long-lived token or persist OAuth access tokens. Keep the upload and production
read processes unchanged. Hold promotion until the reviewed SHA passes CI and
a staging dry run; live canaries require separate exact-video authorizations.

On a crash, timeout, mismatched provider response, or uncertain ledger write
the recorded state is UNKNOWN and no further publication in that channel is
allowed. Compare YouTube's actual visibility and exact video ID via a read-only
account before any manual operations decision. No retries, resetting the ledger
or deleting evidence. Emergency visibility changes are separate owner decisions.

References:
- https://developers.google.com/youtube/data/reference/rest/v3/videos/update
- https://developers.google.com/youtube/terms/developer-policies
