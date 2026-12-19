"""Owner-only approval page; never holds uploader privileges."""
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
import re
import sqlite3
from time import time
from urllib.parse import parse_qs

import jwt

from .youtube_batch_approval import canonical
from .youtube_batch_issuer import BatchIssuer
from .youtube_batch_transit import transit_signer

LOT_ROUTE = re.compile(r"/lote/([a-f0-9]{32})")


def create_approval_app(*, pending, state, cloudflare_issuer, audience, owner,
                        origin, channel, release, public_key, transit_write,
                        mount, key_name, version, clock=time, resolve_key=None):
    """The bounded pending loader and authenticated Transit writer are local services."""
    if (
        not re.fullmatch(r"https://[a-z0-9-]+\.cloudflareaccess\.com", cloudflare_issuer)
        or not re.fullmatch(r"https://[a-z0-9.-]+", origin)
        or not re.fullmatch(r"[a-f0-9]{64}", audience)
        or not owner
    ):
        raise ValueError("Invalid approval service configuration.")
    if resolve_key is None:
        jwks = jwt.PyJWKClient(cloudflare_issuer + "/cdn-cgi/access/certs", timeout=4, lifespan=120)

        def resolve_key(token):
            return jwks.get_signing_key_from_jwt(token).key

    issuer = BatchIssuer(
        state, owner=owner, issuer=origin, channel=channel, release=release,
        public_key=public_key, sign=transit_signer(transit_write, mount=mount,
        key_name=key_name, version=version, public_key=public_key),
    )

    def app(env, start):
        def reply(status, body):
            start(status, [
                ("Content-Type", "text/html; charset=utf-8"),
                ("Cache-Control", "no-store"),
                ("Referrer-Policy", "same-origin"),
                ("X-Content-Type-Options", "nosniff"),
                ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"),
            ])
            return [body.encode("utf-8")]

        route = LOT_ROUTE.fullmatch(env.get("PATH_INFO", ""))
        if not route:
            return reply("404 Not Found", "Lote no encontrado")
        try:
            token = env.get("HTTP_CF_ACCESS_JWT_ASSERTION", "")
            if not 0 < len(token) <= 8192 or jwt.get_unverified_header(token).get("alg") != "RS256":
                raise ValueError()
            claims = jwt.decode(token, resolve_key(token), algorithms=["RS256"], audience=audience,
                                issuer=cloudflare_issuer,
                                options={"require": ["iss", "aud", "sub", "iat", "exp", "type"]})
            if claims["sub"] != owner or claims["type"] != "app" or claims["aud"] not in (audience, [audience]):
                raise ValueError()
        except (jwt.PyJWTError, KeyError, TypeError, ValueError, OSError):
            return reply("403 Forbidden", "Acceso denegado")

        method = env.get("REQUEST_METHOD")
        if method not in ("GET", "POST"):
            return reply("405 Method Not Allowed", "Método inválido")
        if method == "POST":
            if env.get("HTTP_ORIGIN") != origin or env.get("CONTENT_TYPE") != "application/x-www-form-urlencoded":
                return reply("403 Forbidden", "Origen no autorizado")
            try:
                size = int(env.get("CONTENT_LENGTH", "0"))
                if not 0 < size <= 256:
                    raise ValueError()
                raw = env["wsgi.input"].read(size)
                if len(raw) != size:
                    raise ValueError()
                data = parse_qs(raw.decode("ascii"), strict_parsing=True, max_num_fields=2)
                if set(data) != {"nonce", "decision"} or any(len(v) != 1 for v in data.values()):
                    raise ValueError()
                nonce, decision = data["nonce"][0], data["decision"][0]
                if not re.fullmatch(r"[A-Za-z0-9_-]{43}", nonce) or decision not in ("approve", "reject"):
                    raise ValueError()
            except (ValueError, KeyError):
                return reply("400 Bad Request", "Formulario inválido")

        try:
            lot = route[1]
            manifest, entries = pending(lot)
            items = manifest["items"]
            if manifest["batch"] != lot or not 1 <= len(items) <= 2 or len(entries) != len(items):
                raise ValueError()
            rows = []
            for item in items:
                meta = entries[item["id"]]["metadata"]
                if (meta["privacy_status"] != "public" or meta.get("originality_reviewed") is not True
                    or meta.get("video_qc_passed") is not True
                    or sha256(canonical(meta)).hexdigest() != item["metadata_sha256"]):
                    raise ValueError()
                when = datetime.fromtimestamp(item["not_before"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                rows.append(f'<li>{escape(meta["title"])} · {when}<p>{escape(meta.get("description", ""))}</p>'
                            f'<small>SHA-256: {escape(item["sha256"])}</small></li>')
            now = int(clock())
            if method == "POST":
                issuer.decide(verified_owner=owner, nonce=nonce, manifest=manifest, decision=decision, now=now)
                return reply("200 OK", "Lote aprobado" if decision == "approve" else "Lote rechazado")
            nonce = issuer.view(verified_owner=owner, manifest=manifest, now=now)
        except (KeyError, ValueError, TypeError, AttributeError, OSError, OverflowError, sqlite3.Error):
            return reply("409 Conflict", "No se registró una decisión. Verifica el lote antes de continuar.")
        return reply("200 OK",
                     "<!doctype html><html lang='es'><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
                     "<title>Aprobar lote</title><main><h1>Aprobar lote</h1>"
                     f"<p>Canal: {escape(channel)} · Público en YouTube</p><ol>{''.join(rows)}</ol>"
                     f"<form method='post'><input type='hidden' name='nonce' value='{nonce}'>"
                     "<button name='decision' value='approve'>Aprobar lote</button> "
                     "<button name='decision' value='reject'>Rechazar</button></form></main></html>")

    return app
