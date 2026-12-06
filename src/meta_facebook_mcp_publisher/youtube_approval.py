"""Verify an offline owner's one-use approval for precisely one private upload."""
from __future__ import annotations

import base64
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from contextlib import contextmanager
from time import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

MAX_APPROVAL_TTL = 600
MAX_PRIVATE_VIDEO_BYTES = 128 * 1024 * 1024


def canonical(document: dict) -> bytes:
    return json.dumps(document, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("ascii")


def verify_approval(document, signature: str, expected: dict, public_key_file: str, *,
                    now: int | None = None) -> None:
    """The expected action is computed by the server; caller fields are not trusted."""
    try:
        if type(document) is not dict or set(document) != set(expected) | {"issued_at", "expires_at"}:
            raise ValueError()
        issued, expires = document["issued_at"], document["expires_at"]
        current = int(time()) if now is None else now
        if (type(issued) is not int or type(expires) is not int
                or not issued <= current < expires or not 0 < expires-issued <= MAX_APPROVAL_TTL):
            raise ValueError()
        submitted = {key: document[key] for key in expected}
        if canonical(submitted) != canonical(expected):
            raise ValueError()
        if not public_key_file or not re.fullmatch(r"[A-Za-z0-9+/]{86}==", signature):
            raise ValueError()
        with Path(public_key_file).open("rb") as source:
            public_key = load_pem_public_key(source.read(4097))
        if not isinstance(public_key, Ed25519PublicKey):
            raise ValueError()
        public_key.verify(base64.b64decode(signature, validate=True), canonical(document))
    except (OSError, TypeError, ValueError, InvalidSignature):
        raise ValueError("Owner approval is missing, expired, or does not match this private upload.") from None


@contextmanager
def sealed_copy(source: Path):
    """Copy bounded bytes into a private, process-owned folder and hash that exact copy."""
    with TemporaryDirectory(prefix="cineforge-sealed-") as folder:
        copy = Path(folder) / "approved.mp4"
        digest = sha256()
        size = 0
        with source.open("rb") as incoming, copy.open("xb") as outgoing:
            while chunk := incoming.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_PRIVATE_VIDEO_BYTES:
                    raise ValueError("Staging private upload exceeds the approved file limit.")
                outgoing.write(chunk)
                digest.update(chunk)
        if size == 0:
            raise ValueError("The staged video is empty.")
        yield (copy, digest.hexdigest(), size)
