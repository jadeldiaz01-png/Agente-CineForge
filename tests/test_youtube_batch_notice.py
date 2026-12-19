from hashlib import sha256
import json
import sqlite3

from meta_facebook_mcp_publisher.youtube_batch_approval import canonical
from meta_facebook_mcp_publisher.youtube_batch_notice import pending_notice


def test_only_matching_pending_lots_yield_non_authorizing_notice(tmp_path):
    state = tmp_path / "state.sqlite"
    with sqlite3.connect(state) as db:
        db.execute("CREATE TABLE approval_decisions(lot text, state text)")
    meta = dict(title="Short A", description="private-by-default preview detail",
                privacy_status="public", video_qc_passed=True, originality_reviewed=True)
    pending = tmp_path / "pending"
    pending.mkdir()
    lot = "a" * 32
    item = "b" * 32
    path = pending / (lot + ".json")
    manifest = dict(batch=lot, not_after=300, items=[dict(id=item, metadata_sha256=sha256(canonical(meta)).hexdigest())])
    data = dict(manifest=manifest, entries={item: {"metadata": meta}})
    path.write_text(json.dumps(data))
    cfg = dict(lot=lot, pending_dir=pending, state=state, origin="https://review.example.com",
               channel="UC" + "c" * 22, release="d" * 40, now=100)
    result = pending_notice(**cfg)
    assert result["review_url"] == f"https://review.example.com/lote/{lot}"
    assert result["titles"] == ["Short A"] and result["visibility"] == "public"
    assert meta["description"] not in str(result)
    assert result["notice_id"] == pending_notice(**cfg)["notice_id"]
    assert pending_notice(**(cfg | {"now": 280})) is None
    meta["title"] = "Changed title"
    path.write_text(json.dumps(data))
    assert pending_notice(**cfg) is None
    meta["title"] = "Short A"
    path.write_text(json.dumps(data))
    with sqlite3.connect(state) as db:
        db.execute("INSERT INTO approval_decisions VALUES(?,?)", (lot, "reject"))
    assert pending_notice(**cfg) is None


def test_notifier_refuses_uploader_and_signer_credentials():
    import pytest
    from meta_facebook_mcp_publisher.youtube_batch_notice import read_notices
    for secret in ("YOUTUBE_OAUTH_ACCESS_TOKEN", "VAULT_TOKEN", "CINEFORGE_APPROVAL_VAULT_TOKEN_FILE"):
        with pytest.raises(ValueError, match="unexpected credentials"):
            read_notices({"CINEFORGE_NOTICE_ENABLED": "true", secret: "synthetic"}, 100)
