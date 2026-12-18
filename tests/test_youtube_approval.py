import base64
from hashlib import sha256
from time import time
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from meta_facebook_mcp_publisher import youtube_mcp_server as mcp
from meta_facebook_mcp_publisher.youtube_approval import canonical

CHAN = "UC" + "a" * 22
SHA = "b" * 40
ID = "c" * 32


@pytest.fixture
def attempt(monkeypatch, tmp_path):
    a = tmp_path / "clip.mp4"
    a.write_bytes(b"synthetic-video-fixture")
    ledger = tmp_path / "local.db"
    ledger.touch()
    owner = Ed25519PrivateKey.generate()
    pub = tmp_path / "public.pem"
    pub.write_bytes(owner.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))
    for key, value in (
        ("YOUTUBE_PUBLISHING_ENABLED", "true"), ("YOUTUBE_ALLOWED_VIDEO_DIR", str(tmp_path)),
        ("YOUTUBE_LEDGER_PATH", str(ledger)), ("YOUTUBE_APPROVED_RELEASE_SHA", SHA),
        ("YOUTUBE_OWNER_APPROVAL_PUBLIC_KEY_FILE", str(pub)),
    ):
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(mcp, "_load_secret_file", lambda: None)
    service = Mock()
    service.prepare_upload.return_value.access_token = "offline-only"
    def pretend_upload(req, *, prepared):
        assert prepared is service.prepare_upload.return_value
        assert req.video_path != a
        assert req.video_path.read_bytes() == b"synthetic-video-fixture"
        return Mock(status="CONFIRMED", remote_id="d"*11, ok=True, error=None)
    service.publish_video.side_effect = pretend_upload
    monkeypatch.setattr(mcp, "_configured_client", lambda: (service, CHAN, "offline-only"))
    now = int(time())
    approval = {"version":1,"action":"youtube.private_upload","release_sha":SHA,
        "approval_id":ID,"channel_id":CHAN,"video_sha256":sha256(a.read_bytes()).hexdigest(),
        "video_bytes":a.stat().st_size,"title":"Test","description":"Draft","tags":[],
        "category_id":"22","privacy_status":"private","made_for_kids":False,
        "video_qc_passed":True,"originality_reviewed":True,"issued_at":now-1,"expires_at":now+120}
    options = dict(video_path=a.name,title="Test",description="Draft",made_for_kids=False,
        video_qc_passed=True,originality_reviewed=True,idempotency_key=ID)
    return options, approval, owner, service, a


def invoke(a, **overrides):
    options, doc, owner, _, _ = a
    signed = base64.b64encode(owner.sign(canonical(doc))).decode("ascii")
    return mcp.upload_youtube_video(**dict(options,owner_approval=doc,owner_signature=signed,**overrides))


def test_boolean_is_not_owner_approval(attempt):
    opts, _, _, client, _ = attempt
    with pytest.raises(ValueError, match="signed owner approval"):
        mcp.upload_youtube_video(human_approved=True, **opts)
    client.publish_video.assert_not_called()


def test_valid_grant_is_one_use(attempt):
    assert invoke(attempt)["ok"] is True
    with pytest.raises(ValueError, match="already used"):
        invoke(attempt)
    attempt[3].publish_video.assert_called_once()


def test_changed_bytes_and_metadata_fail(attempt):
    opts, _, _, client, path = attempt
    attempt[0]["title"] = "Different"
    with pytest.raises(ValueError, match="does not match"):
        invoke(attempt)
    opts["title"] = "Test"
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="does not match"):
        invoke(attempt)
    client.publish_video.assert_not_called()


def test_expired_approval_rejected(attempt):
    attempt[1]["issued_at"]-=200
    attempt[1]["expires_at"]-=200
    with pytest.raises(ValueError, match="expired"):
        invoke(attempt)
    attempt[3].publish_video.assert_not_called()


def test_keeps_public_and_unlisted_off(attempt):
    for visibility in ("public", "unlisted"):
        with pytest.raises(ValueError, match="only supports private"):
            invoke(attempt, privacy_status=visibility)
    attempt[3].publish_video.assert_not_called()


def test_missing_ledger_cannot_be_recreated_by_request(attempt, monkeypatch, tmp_path):
    absent = tmp_path / "absent.db"
    monkeypatch.setenv("YOUTUBE_LEDGER_PATH",str(absent))
    with pytest.raises(ValueError, match="ledger is unavailable"):
        invoke(attempt)
    assert not absent.exists()
    attempt[3].publish_video.assert_not_called()


def test_wrong_signer_rejected(attempt):
    opts, doc, _, client, _ = attempt
    fake=Ed25519PrivateKey.generate().sign(canonical(doc))
    with pytest.raises(ValueError,match="does not match"):
        mcp.upload_youtube_video(**opts,owner_approval=doc,owner_signature=base64.b64encode(fake).decode("ascii"))
    client.publish_video.assert_not_called()


def test_public_is_separately_enabled_and_signed(attempt, monkeypatch):
    monkeypatch.setenv("YOUTUBE_MCP_PUBLIC_UPLOAD_ENABLED", "true")
    with pytest.raises(ValueError, match="only supports private"):
        invoke(attempt, privacy_status="public")
    monkeypatch.setenv("YOUTUBE_PUBLIC_POSTING_AUDITED", "true")
    with pytest.raises(ValueError, match="does not match"):
        invoke(attempt, privacy_status="public")
    attempt[3].publish_video.assert_not_called()
    attempt[1].update(action="youtube.public_upload", privacy_status="public")
    with pytest.raises(ValueError, match="does not match"):
        invoke(attempt)
    assert invoke(attempt, privacy_status="public")["ok"]
    assert attempt[3].publish_video.call_args.args[0].metadata["privacy_status"] == "public"
    with pytest.raises(ValueError, match="already used"):
        invoke(attempt, privacy_status="public")
    attempt[3].publish_video.assert_called_once()


def test_public_upload_refreshes_missing_access_token_after_owner_approval(attempt, monkeypatch):
    _, approval, _, client, _ = attempt
    monkeypatch.setenv("YOUTUBE_MCP_PUBLIC_UPLOAD_ENABLED", "true")
    monkeypatch.setenv("YOUTUBE_PUBLIC_POSTING_AUDITED", "true")
    monkeypatch.setattr(mcp, "_configured_client", lambda: (client, CHAN, ""))
    client.prepare_upload.return_value.access_token = "renewed-fixture-access-token"
    approval.update(action="youtube.public_upload", privacy_status="public")
    assert invoke(attempt, privacy_status="public")["ok"]
    client.prepare_upload.assert_called_once_with("", CHAN)
    assert client.publish_video.call_args.args[0].access_token == "renewed-fixture-access-token"
    with pytest.raises(ValueError, match="already used"):
        invoke(attempt, privacy_status="public")
    client.publish_video.assert_called_once()


def test_refresh_failure_does_not_consume_owner_approval(attempt, monkeypatch, tmp_path):
    _, _, _, client, _ = attempt
    monkeypatch.setattr(mcp, "_configured_client", lambda: (client, CHAN, ""))
    client.prepare_upload.side_effect = RuntimeError("fixture private detail")
    result = invoke(attempt)
    assert result["failed_gates"] == ["YOUTUBE_UPLOAD_PREFLIGHT_FAILED"]
    assert "fixture private detail" not in repr(result)
    assert (tmp_path / "local.db").stat().st_size == 0
    client.publish_video.assert_not_called()


def test_bad_owner_approval_never_requests_refresh(attempt, monkeypatch):
    options, _, _, client, _ = attempt
    monkeypatch.setattr(mcp, "_configured_client", lambda: (client, CHAN, ""))
    options["title"] = "Not approved"
    with pytest.raises(ValueError, match="does not match"):
        invoke(attempt)
    client.prepare_upload.assert_not_called()
    client.publish_video.assert_not_called()
