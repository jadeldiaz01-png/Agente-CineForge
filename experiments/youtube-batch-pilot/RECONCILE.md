
# Reconcile a batch upload without re-sending

References: [YouTube videos.list](https://developers.google.com/youtube/v3/docs/videos/list) and
[Google's resumable upload guide](https://developers.google.com/youtube/data/guides/using_resumable_upload_protocol).

If a previous attempt securely recorded a YouTube ID, read back that exact ID using
the same verified account. Release the next clip only when the correct channel and
public visibility are confirmed and YouTube reports successful processing. Missing,
mismatched, private, or failed evidence is not confirmation.

If no provider ID was captured, hold. Do not guess by title or start a new upload.
The resumable-session status mechanism is distinct; using it would require safely
retaining and scoping the original session URL. It is not enabled by this commit.

This is a read-only component. It does not yet publish or change durable state.
