from base64 import b64decode, b64encode

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from meta_facebook_mcp_publisher.youtube_batch_transit import transit_signer


def make(key, write):
    return transit_signer(write, mount="transit", key_name="cineforge-batch", version=2,
                          public_key=key.public_key())


def response(key, data, version=2):
    sig = b64encode(key.sign(data)).decode()
    return {"data": {"signature": f"vault:v{version}:{sig}"}}


def test_exact_receipt_is_signed_by_the_pinned_key():
    key = Ed25519PrivateKey.generate()

    def write(path, args):
        assert path == "transit/sign/cineforge-batch"
        assert args["key_version"] == 2
        return response(key, b64decode(args["input"]))

    assert make(key, write)(b"receipt") == key.sign(b"receipt")


@pytest.mark.parametrize("mode", ["wrong_key", "wrong_bytes", "wrong_version", "no_result", "offline"])
def test_bad_response_never_yields_signature(mode):
    key = Ed25519PrivateKey.generate()

    def write(*_):
        if mode == "offline":
            raise OSError("confidential")
        if mode == "no_result":
            return {}
        return response(Ed25519PrivateKey.generate() if mode == "wrong_key" else key,
                        b"other" if mode == "wrong_bytes" else b"receipt",
                        version=1 if mode == "wrong_version" else 2)

    with pytest.raises(ValueError, match="Transit did not return"):
        make(key, write)(b"receipt")
