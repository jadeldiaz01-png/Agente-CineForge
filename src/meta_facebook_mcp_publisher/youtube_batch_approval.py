"""Strict approval receipt parser for a dedicated batch issuer; no side effects."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Callable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ACTION = "cineforge.youtube.public_batch.v1"
MAX_TTL_SECONDS = 1800
MAX_RECEIPT_BYTES = 32768
PILOT_CAP = 2
BATCH_FIELDS = {"action", "issuer", "owner", "channel", "release", "batch", "iat", "exp", "items"}
ITEM_FIELDS = {"id", "sha256", "bytes", "not_before", "metadata_sha256"}

@dataclass(frozen=True)
class Item:
    id: str
    sha256: str
    bytes: int
    not_before: int
    metadata_sha256: str

@dataclass(frozen=True)
class VerifiedBatch:
    batch: str
    issuer: str
    channel: str
    release: str
    expires: int
    items: tuple[Item, ...]

def canonical(data: dict) -> bytes:
    return json.dumps(data,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")

def validate_receipt(raw: bytes, signature: bytes, *, key: Ed25519PublicKey,
                     issuer: str, owner: str, channel: str, release: str, now: int,
                     is_revoked: Callable[[str], bool]) -> VerifiedBatch:
    """Expected claims and the public key must come from protected service config."""
    try:
        if not isinstance(raw,bytes) or not 0<len(raw)<=MAX_RECEIPT_BYTES or type(signature) is not bytes or len(signature)!=64:
            raise ValueError()
        if not isinstance(key,Ed25519PublicKey) or not issuer or not owner or not channel or not re.fullmatch(r"[a-f0-9]{40}",release):
            raise ValueError()
        key.verify(signature,raw)
        p=json.loads(raw)
        if type(p) is not dict or set(p)!=BATCH_FIELDS or canonical(p)!=raw:
            raise ValueError()
        if (p["action"],p["issuer"],p["owner"],p["channel"],p["release"])!=(ACTION,issuer,owner,channel,release):
            raise ValueError()
        if not re.fullmatch(r"[a-f0-9]{32}",p["batch"]) or type(p["iat"]) is not int or type(p["exp"]) is not int:
            raise ValueError()
        if not (p["iat"]<=now<p["exp"]<=p["iat"]+MAX_TTL_SECONDS):
            raise ValueError()
        if not isinstance(p["items"],list) or not 1<=len(p["items"])<=PILOT_CAP:
            raise ValueError()
        seen=set();items=[]
        previous=p["iat"]
        for raw_item in p["items"]:
            if type(raw_item) is not dict or set(raw_item)!=ITEM_FIELDS:
                raise ValueError()
            item=Item(**raw_item)
            if not re.fullmatch(r"[a-f0-9]{32}",item.id) or item.id in seen:
                raise ValueError()
            if any(not re.fullmatch(r"[a-f0-9]{64}",s) for s in (item.sha256,item.metadata_sha256)):
                raise ValueError()
            if type(item.bytes) is not int or not 0<item.bytes<=128*1024*1024:
                raise ValueError()
            if type(item.not_before) is not int or not previous<=item.not_before<p["exp"]:
                raise ValueError()
            previous=item.not_before;seen.add(item.id);items.append(item)
        if is_revoked(p["batch"]) is not False:
            raise ValueError()
        return VerifiedBatch(p["batch"],issuer,channel,release,p["exp"],tuple(items))
    except (InvalidSignature,UnicodeError,ValueError,TypeError,OverflowError,RecursionError,RuntimeError,OSError):
        raise ValueError("Batch approval denied.") from None

def matches_item(item: Item, *, file_sha256: str, file_bytes: int, metadata: dict, now: int, expires: int) -> bool:
    """Use the already sealed file's digest; never trust an unsealed path's digest."""
    try:
        return (item.not_before<=now<expires and type(file_bytes) is int and type(metadata) is dict
                and metadata.get("privacy_status")=="public" and metadata.get("originality_reviewed") is True
                and metadata.get("video_qc_passed") is True
                and (item.sha256,item.bytes,item.metadata_sha256)==
                (file_sha256,file_bytes,sha256(canonical(metadata)).hexdigest()))
    except (ValueError,TypeError,OverflowError,RecursionError):
        return False
