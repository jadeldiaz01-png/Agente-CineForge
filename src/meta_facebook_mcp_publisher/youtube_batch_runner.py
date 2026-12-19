"""Bounded, opt-in consumer of the protected CineForge inbox."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re

from .youtube_batch_inbox import _exact_path, run_local_inbox

_FLAGS = (
    "YOUTUBE_BATCH_WORKER_ENABLED",
    "YOUTUBE_MCP_PUBLIC_UPLOAD_ENABLED",
    "YOUTUBE_PUBLIC_POSTING_AUDITED",
)
_HOLD = frozenset(("unknown", "reconciliation_required", "writer_mismatch", "disabled", "paused_for_reconciliation"))
_MAX_ENTRIES = 64


def _live_client():
    # Reuse the existing approved connector and protected environment.
    # Import and construct only after explicitly enabling batch processing.
    from .youtube_mcp_server import _configured_client
    client, _, _ = _configured_client()
    return client


def tick(env, *, client_factory=_live_client, process=run_local_inbox):
    """Run a single local poll, never accepting jobs or credentials over HTTP."""
    if not all(env.get(flag) == "true" for flag in _FLAGS):
        return {"paused": "disabled", "results": {}}
    release = env.get("CINEFORGE_RELEASE_SHA", "")
    if not re.fullmatch(r"[a-f0-9]{40}", release) or env.get("YOUTUBE_APPROVED_RELEASE_SHA") != release:
        return {"paused": "release_mismatch", "results": {}}
    root = _exact_path(Path(env["YOUTUBE_BATCH_INBOX"]), directory=True)
    jobs = []
    with os.scandir(root) as entries:
        for i, entry in enumerate(entries, 1):
            if i > _MAX_ENTRIES:
                return {"paused": "inbox_over_capacity", "results": {}}
            if re.fullmatch(r"[a-f0-9]{32}\.json", entry.name) and entry.is_file(follow_symlinks=False):
                jobs.append(entry.name)
    if not jobs:
        return {"paused": None, "results": {}}
    client = client_factory()
    results = {}
    for job in sorted(jobs):
        status = process(env=env, job_name=job, client=client)
        results[job[:-5]] = status
        if status in _HOLD:
            return {"paused": status, "results": results}
    return {"paused": None, "results": results}


def main():
    # Do not emit exception messages; credentials and upload details can occur in them.
    try:
        result = tick(os.environ)
    except Exception:
        raise SystemExit("CineForge batch consumer failed closed.") from None
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
