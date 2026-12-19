from base64 import b64decode, b64encode
from hashlib import sha256
from io import BytesIO
import json
import re
import sqlite3
from time import time
from urllib.parse import urlencode

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from meta_facebook_mcp_publisher.youtube_batch_dispatch import dispatch

from meta_facebook_mcp_publisher.youtube_batch_approval import canonical, validate_receipt
from meta_facebook_mcp_publisher.youtube_batch_page import create_approval_app

ORIGIN = "https://approvals.example.com"
CF = "https://team.cloudflareaccess.com"
LOT = "b" * 32
ITEM = "a" * 32
AUD = "c" * 64
SHA = "d" * 40


@pytest.fixture
def page(tmp_path):
    now = int(time())
    browser = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    signer = ed25519.Ed25519PrivateKey.generate()
    metadata = {"title": "<Short>", "description": "Descripción", "privacy_status": "public",
                "originality_reviewed": True, "video_qc_passed": True}
    lot = {"batch": LOT, "not_after": now + 150,
           "items": [{"id": ITEM, "sha256": "e"*64, "bytes": 123, "not_before": now + 5,
                      "metadata_sha256": sha256(canonical(metadata)).hexdigest()}]}
    calls = []
    state = tmp_path / "issuer.sqlite"

    def write(path, body):
        calls.append(path)
        return {"data": {"signature": "vault:v1:" + b64encode(signer.sign(b64decode(body["input"]))).decode()}}

    app = create_approval_app(
        pending=lambda _: (lot, {ITEM: {"metadata": metadata}}), state=state,
        cloudflare_issuer=CF, audience=AUD, owner="owner", origin=ORIGIN,
        channel="channel", release=SHA, public_key=signer.public_key(),
        transit_write=write, mount="transit", key_name="batch", version=1,
        clock=lambda: now, resolve_key=lambda _: browser.public_key())

    def request(method="GET", *, subject="owner", audience=AUD, auth=True,
                origin=ORIGIN, nonce="", decision="approve"):
        token = jwt.encode(dict(iss=CF, aud=[audience], sub=subject, iat=now,
                                exp=now + 100, type="app"), browser, algorithm="RS256")
        raw = urlencode({"nonce": nonce, "decision": decision}).encode()
        result = []
        body = b"".join(app(dict(PATH_INFO=f"/lote/{LOT}", REQUEST_METHOD=method,
                                HTTP_CF_ACCESS_JWT_ASSERTION=token if auth else "",
                                HTTP_ORIGIN=origin, CONTENT_LENGTH=str(len(raw)),
                                CONTENT_TYPE="application/x-www-form-urlencoded", **{"wsgi.input": BytesIO(raw)}),
                            lambda status, headers: (result.append(status),
                                                     result.append(dict(headers)))))
        assert result[1]["Referrer-Policy"] == "same-origin"
        found = re.search(rb"value='([A-Za-z0-9_-]{43})'", body)
        return int(result[0][:3]), body, found[1].decode() if found else None

    return request, calls, state, lot, metadata, signer.public_key(), now


def test_approval_is_one_use_and_verifies_as_actual_batch(page):
    request, calls, state, _, _, public, now = page
    code, body, nonce = request()
    assert code == 200 and b"&lt;Short&gt;" in body and not calls
    assert request("POST", nonce=nonce)[0] == 200
    assert request("POST", nonce=nonce)[0] == 409
    with sqlite3.connect(state) as db:
        raw, sig = db.execute("SELECT payload,signature FROM approval_decisions").fetchone()
    verified = validate_receipt(raw, sig, key=public, issuer=ORIGIN, owner="owner",
                                channel="channel", release=SHA, now=now, is_revoked=lambda _: False)
    assert verified.items[0].id == ITEM and calls == ["transit/sign/batch"]


def test_other_identity_and_origin_cannot_approve(page):
    request, calls, *_ = page
    assert request(auth=False)[0] == 403
    assert request(subject="another")[0] == 403
    assert request(audience="x"*64)[0] == 403
    _, _, nonce = request()
    assert request("POST", nonce=nonce, origin="https://other.example.com")[0] == 403
    assert request("POST", nonce=nonce, origin="null")[0] == 403
    assert request("POST", nonce=nonce, origin="")[0] == 403
    assert not calls


def test_reject_saves_no_signature(page):
    request, calls, state, *_ = page
    _, _, nonce = request()
    assert request("POST", nonce=nonce, decision="reject")[0] == 200
    with sqlite3.connect(state) as db:
        assert db.execute("SELECT state,signature FROM approval_decisions").fetchall() == [("reject", None)]
    assert not calls


def test_manifest_and_new_metadata_cannot_replace_preview(page):
    request, calls, _, lot, metadata, *_ = page
    _, _, nonce = request()
    metadata["title"] = "Otro"
    lot["items"][0]["metadata_sha256"] = sha256(canonical(metadata)).hexdigest()
    assert request("POST", nonce=nonce)[0] == 409
    assert not calls


def test_browser_to_protected_inbox_without_youtube(page, tmp_path):
    request, _, state, lot, metadata, pub, now = page
    pending = tmp_path / "pending"
    pending.mkdir()
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    key = tmp_path / "pub.pem"
    key.write_bytes(pub.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))
    manifest = pending / (LOT + ".json")
    def save_ready():
        manifest.write_text(json.dumps({"manifest": lot, "entries": {ITEM: {
            "name": "fake.mp4", "metadata": metadata}}}))
    save_ready()
    env = {"CINEFORGE_APPROVAL_" + k: str(v) for k, v in {
        "DISPATCH_ENABLED": "true", "STATE": state, "PENDING": pending, "INBOX": inbox,
        "ISSUER_PUBLIC_KEY": key, "ORIGIN": ORIGIN, "OWNER_SUB": "owner",
        "CHANNEL_ID": "channel", "RELEASE": SHA}.items()}
    with pytest.raises(ValueError, match="Approval missing"):
        dispatch(env, LOT, now)
    assert not list(inbox.iterdir())
    _, _, nonce = request()
    assert request("POST", nonce=nonce)[0] == 200
    assert dispatch(env, LOT, now) == (ITEM + ".json",)
    assert dispatch(env, LOT, now) == (ITEM + ".json",)
    assert len(list(inbox.iterdir())) == 1
    metadata["title"] = "Cambió"
    save_ready()
    with pytest.raises(ValueError, match="Metadata not approved"):
        dispatch(env, LOT, now)
    assert json.loads((inbox / (ITEM + ".json")).read_text())["metadata"]["title"] == "<Short>"
