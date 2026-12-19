# CineForge batch service templates

These units are disabled by default. Do not create the enable files until a
reviewed staging install proves correct ownership, permissions, rollback and the
guardrails of the exact release. They do not replace the existing manual service.

- Approval account: only read pending manifests, validate an owner-only Access
  application, write its own decision database, and use a sign-only Transit token.
  Set `CINEFORGE_APPROVAL_VAULT_TOKEN_FILE` to the systemd credential file,
  `/run/credentials/cineforge-batch-approval.service/transit-token`, not the
  original token file. The approval environment must contain no YouTube credentials.
- Dispatch account: no network or signing credential. It reads committed
  decisions and writes the inbox. Trigger the instance for the exact lot only;
  duplicate delivery must not duplicate a job.
- Publisher account: reads inbox and issuer database without writing either, uses
  the existing YouTube credential and shares its ledger with the manual path.
  The approved upload ledger must be the same inode and have an accessible
  journal; do not create a separate production ledger. Put only the ledger
  directory on the publisher writable list. Never give this account the Transit
  credential. Validate both accounts' actual read/write boundaries before enabling.
- Roll back by stopping/disabling the new timer and services and removing their
  enable files. Preserve the shared ledger and any uncertain publications. Never
  retry an upload whose receipt is missing or uncertain.

Unresolved deployment inputs: provision the owner-only Access application and a
revocable service credential; connect staging of the exact media with owner-visible
preview; wire the approval event to the exact dispatch instance under a separate
service identity; validate the deployment-time path of the shared ledger and verify
the activation, ordering, rotation and rollback on the server. No production
paths or credential contents belong in this repository.
