# Upload publicly after exact owner authorization

Keep private as the default. Allow public only with both the dedicated MCP
opt-in and the existing public-posting policy gate. Sign the exact release,
file, channel, metadata and public visibility under a separate action name.
Use the same persistent per-channel upload ledger and single attempt. Treat
an absent or mismatched provider visibility readback as unknown, never as a
reason to upload again. Reject unlisted. No changes to the editorial tool.

1. Add offline fixtures for disabled public upload, cross-visibility signature
   rejection, successful public approval, and provider readback mismatches.
2. Extend the tool and YouTube provider adapter; keep both public flags off in
   existing deployments. Run all local tests and independent review.
3. Verify exact release in staging, with a mock provider and no publication;
   retain rollback and exact version approval before deployment. Verify the
   ChatGPT catalog after rollout. A real test requires a separately signed video.
