"""Loopback-only lifecycle for the approval service; contains no YouTube client."""
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from wsgiref.simple_server import WSGIRequestHandler, make_server

from cryptography.hazmat.primitives.serialization import load_pem_public_key

from .youtube_batch_page import create_approval_app


def _read(path, limit, *, secret=False):
    path = Path(path)
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError("Unsafe input path")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC), "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_mode & (0o077 if secret else 0o022):
            raise ValueError("Unsafe input permissions")
        data = f.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError("Invalid input size")
    return data


def _pending(root):
    root = Path(root)
    if not root.is_absolute() or root.resolve() != root or not root.is_dir() or root.stat().st_mode & 0o022:
        raise ValueError("Unsafe pending lot directory")

    def load(lot):
        if not re.fullmatch(r"[a-f0-9]{32}", lot):
            raise ValueError("Invalid lot")
        data = json.loads(_read(root / (lot + ".json"), 65536))
        if type(data) is not dict or set(data) != {"manifest", "entries"}:
            raise ValueError("Invalid pending lot format")
        return data["manifest"], data["entries"]
    return load


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Vault redirect denied")


def _writer(origin, token_file, mount, key):
    url = urlsplit(origin)
    if (url.scheme not in ("https", "http") or url.username or url.password
        or url.path or url.query or url.fragment or not url.hostname
        or (url.scheme == "http" and url.hostname != "127.0.0.1")):
        raise ValueError("Invalid Vault origin")
    if not all(re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", x) for x in (mount, key)):
        raise ValueError("Invalid Vault scope")
    allowed = f"{mount}/sign/{key}"
    opener = build_opener(ProxyHandler({}), _NoRedirect())

    def write(path, body):
        if path != allowed:
            raise ValueError("Vault path outside signer scope")
        token = _read(token_file, 1024, secret=True).strip().decode("ascii")
        if not re.fullmatch(r"[A-Za-z0-9._-]{16,1024}", token):
            raise ValueError("Invalid signing credential")
        req = Request(origin + "/v1/" + allowed, data=json.dumps(body).encode(),
                      headers={"X-Vault-Token": token, "Content-Type": "application/json"}, method="POST")
        with opener.open(req, timeout=3) as response:
            raw = response.read(8193)
        if len(raw) > 8192:
            raise ValueError("Oversized signer response")
        return json.loads(raw)
    return write


def from_environment(env):
    if env.get("CINEFORGE_APPROVAL_ENABLED") != "true" or any(k.startswith("YOUTUBE_") for k in env):
        raise ValueError("Approval service disabled or mixed with publisher environment")
    def setting(name):
        return env["CINEFORGE_APPROVAL_" + name]
    mount, key = setting("VAULT_MOUNT"), setting("VAULT_KEY")
    state = Path(setting("STATE"))
    if (not state.is_absolute() or state.resolve() != state or not state.parent.is_dir()
        or state.parent.stat().st_uid != os.getuid() or state.parent.stat().st_mode & 0o027):
        raise ValueError("Unsafe issuer state directory")
    if state.exists() and (not state.is_file() or state.stat().st_uid != os.getuid() or state.stat().st_mode & 0o027):
        raise ValueError("Unsafe issuer state file")
    release = setting("RELEASE")
    if not re.fullmatch(r"[a-f0-9]{40}", release):
        raise ValueError("Invalid release")
    return create_approval_app(
        pending=_pending(setting("PENDING")), state=state, cloudflare_issuer=setting("ACCESS_ISSUER"),
        audience=setting("ACCESS_AUD"), owner=setting("OWNER_SUB"), origin=setting("ORIGIN"),
        channel=setting("CHANNEL_ID"), release=release,
        public_key=load_pem_public_key(_read(setting("ISSUER_PUBLIC_KEY"), 4096)),
        transit_write=_writer(setting("VAULT_ORIGIN"), setting("VAULT_TOKEN_FILE"), mount, key),
        mount=mount, key_name=key, version=int(setting("VAULT_KEY_VERSION")),
    )


class _QuietHandler(WSGIRequestHandler):
    def log_message(self, *args):
        pass

    def get_stderr(self):
        # Avoid printing exception details or remote-supplied identifiers.
        return _Discard()


class _Discard:
    def write(self, value):
        return len(value)

    def flush(self):
        pass


def main():
    os.umask(0o027)
    try:
        app = from_environment(os.environ)
        port = int(os.environ["CINEFORGE_APPROVAL_PORT"])
        if not 1024 <= port <= 65535:
            raise ValueError("Invalid approval port")
    except (KeyError, TypeError, ValueError, OSError):
        raise SystemExit("Approval service refused to start; check the protected configuration.") from None
    with make_server("127.0.0.1", port, app, handler_class=_QuietHandler) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
