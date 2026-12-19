"""Read-only notification projection. Links open a review, never an approval."""
from hashlib import sha256
from pathlib import Path
import re
import sqlite3
from contextlib import closing

from .youtube_batch_approval import canonical, PILOT_CAP, MAX_TTL_SECONDS
from .youtube_batch_service import _pending


def pending_notice(*, lot, pending_dir, state, origin, channel, release, now):
    """Return minimal display fields or None. Run under the notifier identity."""
    try:
        if (
            type(now) is not int or not re.fullmatch(r"[a-f0-9]{32}", lot)
            or not re.fullmatch(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)+", origin)
            or not re.fullmatch(r"[a-f0-9]{40}", release)
            or not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel)
        ):
            return None
        manifest, entries = _pending(pending_dir)(lot)
        until = manifest["not_after"]
        items = manifest["items"]
        if (
            manifest["batch"] != lot or type(until) is not int
            or not 60 <= until - now <= MAX_TTL_SECONDS
            or not 1 <= len(items) <= PILOT_CAP
            or set(entries) != {i["id"] for i in items} or len(entries) != len(items)
        ):
            return None
        titles = []
        for i in items:
            m = entries[i["id"]]["metadata"]
            title = m["title"]
            if (
                m.get("privacy_status") != "public" or m.get("video_qc_passed") is not True
                or m.get("originality_reviewed") is not True
                or sha256(canonical(m)).hexdigest() != i["metadata_sha256"]
                or type(title) is not str or not 1 <= len(title) <= 100
                or not title.isprintable()
            ):
                return None
            titles.append(title)
        path = Path(state)
        if not path.is_absolute() or path.resolve() != path or not path.is_file() or path.stat().st_mode & 0o022:
            return None
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
            if db.execute("SELECT 1 FROM approval_decisions WHERE lot=?", (lot,)).fetchone():
                return None
        return dict(notice_id=sha256(canonical(dict(lot=lot, release=release, manifest=manifest,
                                                    origin=origin, channel=channel))).hexdigest(),
                    review_url=f"{origin}/lote/{lot}", channel_id=channel, visibility="public",
                    titles=titles, expires_at=until)
    except (KeyError, ValueError, TypeError, OSError, AttributeError, sqlite3.Error):
        return None


def read_notices(env, now):
    """Expose only pending summaries; no decision or upload capability."""
    import os
    if env.get("CINEFORGE_NOTICE_ENABLED") != "true" or any(
        name.startswith(("YOUTUBE_", "VAULT_", "CINEFORGE_APPROVAL_VAULT_")) for name in env
    ):
        raise ValueError("Read-only notifier is disabled or has unexpected credentials.")
    root = Path(env["CINEFORGE_NOTICE_PENDING"])
    if not root.is_absolute() or root.resolve() != root or not root.is_dir() or root.stat().st_mode & 0o022:
        raise ValueError("Unsafe pending directory.")
    lots = []
    with os.scandir(root) as entries:
        for i, entry in enumerate(entries, 1):
            if i > 64:
                raise ValueError("Pending directory exceeds polling limit.")
            if re.fullmatch(r"[a-f0-9]{32}\.json", entry.name) and entry.is_file(follow_symlinks=False):
                lots.append(entry.name[:-5])
    notices = [pending_notice(lot=lot, pending_dir=root, state=env["CINEFORGE_NOTICE_STATE"],
                              origin=env["CINEFORGE_NOTICE_ORIGIN"], channel=env["CINEFORGE_NOTICE_CHANNEL_ID"],
                              release=env["CINEFORGE_NOTICE_RELEASE"], now=now) for lot in lots]
    return sorted((n for n in notices if n is not None), key=lambda n: (n["expires_at"], n["notice_id"]))[:5]


def main():
    import json
    import os
    from time import time
    try:
        print(json.dumps({"notices": read_notices(os.environ, int(time()))}, ensure_ascii=True))
    except (KeyError, TypeError, ValueError, OSError):
        raise SystemExit("Approval notices are not available.") from None


if __name__ == "__main__":
    main()
