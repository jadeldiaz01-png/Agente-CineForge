"""Dedicated OpenBao Transit adapter for the browser approval issuer."""

from base64 import b64decode, b64encode
from collections.abc import Callable
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .youtube_batch_approval import MAX_RECEIPT_BYTES


def transit_signer(
    write: Callable[[str, dict], dict],
    *,
    mount: str,
    key_name: str,
    version: int,
    public_key: Ed25519PublicKey,
) -> Callable[[bytes], bytes]:
    """Use only an authenticated deployment-bound client with sign-only rights.

    The caller supplies a client with a fixed trusted origin (no redirects)
    and a scoped credential. Neither path nor version comes from the browser.
    """
    if (
        not isinstance(public_key, Ed25519PublicKey)
        or type(version) is not int
        or version < 1
        or not all(re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", s) for s in (mount, key_name))
    ):
        raise ValueError("Invalid Transit signer configuration.")
    path = f"{mount}/sign/{key_name}"
    prefix = f"vault:v{version}:"

    def sign(data: bytes) -> bytes:
        if type(data) is not bytes or not 0 < len(data) <= MAX_RECEIPT_BYTES:
            raise ValueError("Invalid receipt.")
        try:
            result = write(path, {"input": b64encode(data).decode("ascii"), "key_version": version})
            value = result["data"]["signature"]
            if type(value) is not str or not value.startswith(prefix) or len(value) != len(prefix) + 88:
                raise ValueError()
            signature = b64decode(value[len(prefix):], validate=True)
            public_key.verify(signature, data)
            return signature
        except (InvalidSignature, KeyError, TypeError, ValueError, OSError, RuntimeError):
            raise ValueError("Transit did not return the expected receipt signature.") from None

    return sign
