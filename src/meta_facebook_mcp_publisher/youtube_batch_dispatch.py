"""Deliver a single approved lot to the protected inbox; never calls YouTube."""
import os
from pathlib import Path
import re
import sys
from time import time

from cryptography.hazmat.primitives.serialization import load_pem_public_key

from .youtube_batch_outbox import enqueue_approved
from .youtube_batch_service import _pending, _read


def dispatch(env, lot, now):
    if env.get("CINEFORGE_APPROVAL_DISPATCH_ENABLED") != "true" or any(k.startswith("YOUTUBE_") for k in env):
        raise ValueError("Dispatch is disabled or has publisher credentials")
    if not re.fullmatch(r"[a-f0-9]{32}", lot):
        raise ValueError("Invalid lot")
    def setting(key):
        return env["CINEFORGE_APPROVAL_" + key]
    manifest, entries = _pending(setting("PENDING"))(lot)
    if manifest["batch"] != lot:
        raise ValueError("Wrong pending lot")
    return enqueue_approved(
        state=Path(setting("STATE")), inbox=Path(setting("INBOX")), lot=lot, entries=entries,
        key=load_pem_public_key(_read(setting("ISSUER_PUBLIC_KEY"), 4096)),
        issuer=setting("ORIGIN"), owner=setting("OWNER_SUB"), channel=setting("CHANNEL_ID"),
        release=setting("RELEASE"), now=now,
    )


def main():
    try:
        if len(sys.argv) != 2:
            raise ValueError()
        dispatch(os.environ, sys.argv[1], int(time()))
    except (KeyError, TypeError, ValueError, OSError):
        raise SystemExit("Lot was not dispatched. Verify the committed approval before retrying.") from None


if __name__ == "__main__":
    main()
