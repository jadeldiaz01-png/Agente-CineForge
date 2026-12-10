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
    service.verify_private_upload.return_value = True
    def pretend_upload(req):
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


def test_unverified_privacy_blocks_next_approval(attempt):
    import sqlite3

    opts, doc, _, service, path = attempt
    service.verify_private_upload.return_value = False
    result = invoke(attempt)
    assert result["status"] == "UNKNOWN" and result["video_id"] == "d"*11
    assert result["video_url"] is None
    with sqlite3.connect(path.parent / "local.db") as db:
        db.execute("UPDATE youtube_uploads SET created_at = '2000-01-01T00:00:00+00:00'")
    opts["idempotency_key"] = doc["approval_id"] = "e"*32
    with pytest.raises(ValueError, match="outcome is unresolved"):
        invoke(attempt)
    service.publish_video.assert_called_once()


def test_readback_error_is_sanitized_and_not_retried(attempt):
    service = attempt[3]
    service.verify_private_upload.side_effect = RuntimeError("DO_NOT_LOG_PROVIDER_SECRET")
    result = invoke(attempt)
    assert result["status"] == "UNKNOWN"
    assert "DO_NOT_LOG" not in str(result)
    service.publish_video.assert_called_once()
    service.verify_private_upload.assert_called_once()


@pytest.mark.parametrize("privacy,publish_at,channel,expected", [
    ("private", None, CHAN, True),
    ("public", None, CHAN, False),
    ("unlisted", None, CHAN, False),
    ("private", "2027-01-01T00:00:00Z", CHAN, False),
    ("private", None, "UC"+"b"*22, False),
])
def test_strict_readback_requires_exact_channel_and_private_unscheduled(monkeypatch, privacy, publish_at, channel, expected):
    client = mcp.YouTubeClient()
    mock = Mock()
    body = {"items":[{"id":"d"*11,"snippet":{"channelId":channel},"status":{"privacyStatus":privacy}}]}
    if publish_at:
        body["items"][0]["status"]["publishAt"] = publish_at
    mock.videos.return_value.list.return_value.execute.return_value = body
    monkeypatch.setattr(client, "_service", lambda token: mock)
    assert client.verify_private_upload("fixture-token",CHAN,"d"*11) is expected
    mock.videos.return_value.list.return_value.execute.assert_called_once_with(num_retries=0)
