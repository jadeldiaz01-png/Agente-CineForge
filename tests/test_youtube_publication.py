import base64
import json
from pathlib import Path
import sqlite3
from time import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
import pytest

from meta_facebook_mcp_publisher.youtube_approval import canonical
from meta_facebook_mcp_publisher import youtube_editorial_mcp as entry
from meta_facebook_mcp_publisher.youtube_publication import preview, publish

CH = "UC" + "u" * 22
VID = "F" * 11
REL = "1" * 40
APPROVAL = "a" * 32


class Stub:
    def __init__(self):
        self.privacy = "private"
        self.channel_id = CH
        self.title = "Reviewed short"
        self.processed = "processed"
        self.etag = '"retainedetag"'
        self.calls = []
        self.schedule = None
        self.transport_loss = False

    def channel(self):
        self.calls.append("channel")
        return self.channel_id

    def video(self, video_id):
        self.calls.append(("read", video_id))
        return dict(id=video_id, etag=self.etag,
                    snippet=dict(channelId=CH, title=self.title, description="Original", categoryId="22"),
                    status=dict(privacyStatus=self.privacy, uploadStatus=self.processed,
                                publicStatsViewable=True, embeddable=True, license="youtube",
                                madeForKids=False, publishAt=self.schedule),
                    processingDetails=dict(processingStatus="succeeded"))

    def make_public(self, video_id, settings, etag):
        self.calls.append(("write", video_id, settings, etag))
        if self.transport_loss:
            raise OSError("unknown response")
        self.privacy = "public"
        self.etag = '"postetag"'


@pytest.fixture
def fixture(tmp_path):
    uploads = tmp_path / "uploads.db"
    publications = tmp_path / "publish.db"
    with sqlite3.connect(uploads) as db:
        db.execute("CREATE TABLE youtube_uploads(idempotency_key TEXT PRIMARY KEY, channel_id, video_id, status)")
        db.execute("INSERT INTO youtube_uploads VALUES (?, ?, ?, 'CONFIRMED')", ("b" * 32, CH, VID))
    with sqlite3.connect(publications) as db:
        db.execute("CREATE TABLE youtube_publications(approval_id TEXT PRIMARY KEY, channel_id TEXT, "
                   "video_id TEXT UNIQUE, attempted_at INTEGER, state TEXT)")
    priv = Ed25519PrivateKey.generate()
    pub = tmp_path / "owner.pem"
    pub.write_bytes(priv.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))
    api = Stub()
    payload, _ = preview(api, uploads, CH, VID, REL)
    now = int(time())
    approved = dict(payload, approval_id=APPROVAL, issued_at=now-1, expires_at=now+120)
    api.calls.clear()

    def run(**overrides):
        a = overrides.pop("approval", approved)
        sig = base64.b64encode(priv.sign(canonical(a))).decode()
        return publish(**(dict(api=api, enabled=True, approval=a, signature=sig, public_key=pub,
                               upload_ledger=uploads, publication_ledger=publications,
                               channel_id=CH, video_id=VID, release=REL) | overrides))

    return api, run, approved, publications, uploads


def writes(api):
    return [c for c in api.calls if isinstance(c, tuple) and c[0] == "write"]


def test_disabled_origin_does_not_touch_google(fixture, monkeypatch):
    api, run, *_ = fixture
    with pytest.raises(ValueError, match="disabled"):
        run(enabled=False)
    assert api.calls == []
    monkeypatch.delenv("CINEFORGE_EDITORIAL_PUBLICATION_ENABLED", raising=False)
    with pytest.raises(ValueError, match="disabled"):
        entry.publish_approved_youtube_video(VID, {}, "")


def test_exact_publication_only_once(fixture):
    api, run, _, ledger, _ = fixture
    assert run() == dict(status="CONFIRMED", video_id=VID, visibility="public")
    assert writes(api) == [("write", VID, {"license": "youtube", "embeddable": True,
                                          "publicStatsViewable": True}, '"retainedetag"')]
    with sqlite3.connect(ledger) as d:
        assert d.execute("SELECT state FROM youtube_publications").fetchall() == [("CONFIRMED",)]
    api.privacy, api.etag = "private", '"retainedetag"'
    with pytest.raises(ValueError, match="already used"):
        run()
    assert len(writes(api)) == 1


@pytest.mark.parametrize("field,value", [("title","changed"),("privacy","public"),
                                        ("channel_id","UC"+"x"*22),("processed","failed"),
                                        ("schedule","future"),("etag",'"changed"')])
def test_preconditions_fail_closed(fixture, field, value):
    api, run, *_ = fixture
    setattr(api, field, value)
    with pytest.raises(ValueError):
        run()
    assert writes(api) == []


def test_wrong_or_expired_approval_before_network(fixture):
    api, run, approved, *_ = fixture
    for kwargs in (dict(signature="invalid"),
                   dict(approval=approved | {"expires_at": int(time())-1}),
                   dict(approval=approved | {"to":"unlisted"}),
                   dict(approval=approved | {"release_sha":"0"*40})):
        with pytest.raises(ValueError):
            run(**kwargs)
    assert api.calls == []


def test_requires_confirmed_upload_and_existing_ledgers(fixture, tmp_path):
    api, run, _, _, uploads = fixture
    with sqlite3.connect(uploads) as db:
        db.execute("UPDATE youtube_uploads SET status='UNKNOWN'")
    with pytest.raises(ValueError, match="no confirmed"):
        run()
    nonexistent = tmp_path / "new.db"
    with pytest.raises(ValueError, match="pre-initialized"):
        run(upload_ledger=nonexistent)
    assert not nonexistent.exists() and writes(api) == []


def test_transport_uncertainty_blocks_new_attempt(fixture):
    api, run, approved, ledger, _ = fixture
    api.transport_loss = True
    assert run() == dict(status="UNKNOWN", video_id=VID, retry_allowed=False)
    with sqlite3.connect(ledger) as db:
        assert db.execute("SELECT state FROM youtube_publications").fetchone() == ("UNKNOWN",)
    with pytest.raises(ValueError, match="unresolved"):
        run(approval=approved | {"approval_id":"e"*32})
    assert len(writes(api)) == 1



def test_visibility_http_adapter_uses_fixed_host_status_only(monkeypatch):
    from meta_facebook_mcp_publisher import youtube_publication as mod

    calls = []

    class FakeHTTP:
        def __init__(self, host, timeout):
            assert host == "www.googleapis.com" and timeout == 12

        def request(self, method, path, body, headers):
            calls.append((method, path, json.loads(body), headers.get("If-Match")))

        def getresponse(self):
            return type("Response", (), {"status": 200, "read": lambda self, size: b"{}"})()

        def close(self):
            pass

    monkeypatch.setattr(mod, "HTTPSConnection", FakeHTTP)
    g = mod.GoogleVisibility("a-test-token")
    g.make_public(VID, {"embeddable": True}, "raw-etag")
    assert calls == [("PUT", "/youtube/v3/videos?part=status",
                      {"id": VID, "status": {"embeddable": True, "privacyStatus": "public"}},
                      '"raw-etag"')]


def test_daily_limit_covers_other_video_ids(fixture):
    from meta_facebook_mcp_publisher import youtube_publication as mod

    _, _, _, ledger, _ = fixture
    now = int(time())
    mod._reserve(ledger, "3"*32, CH, VID, now)
    with sqlite3.connect(ledger) as db:
        db.execute("UPDATE youtube_publications SET state='CONFIRMED'")
    with pytest.raises(ValueError, match="daily limit"):
        mod._reserve(ledger, "4"*32, CH, "d"*11, now)
