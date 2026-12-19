"""Internal opt-in dispatch boundary; no public MCP entry point or credential loading."""
from __future__ import annotations
from dataclasses import dataclass
import json
from pathlib import Path
import re
from time import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from .gates import evaluate_platform_publish_gates
from .models import Platform,PlatformPublishRequest
from .youtube_batch_approval import validate_receipt
from .youtube_batch_media import stage_verified_item
from .youtube_batch_reconcile import Readback, check_recorded_public

@dataclass(frozen=True)
class WorkerConfig:
    issuer_key: Ed25519PublicKey
    issuer: str
    owner: str
    channel: str
    release: str
    media_root: Path
    enabled: bool = False
    audited_public: bool = False

def run_approved_item(*,config:WorkerConfig,receipt:bytes,proof:bytes,item_id:str,name:str,metadata:dict,
                      client,reservation,revoked,clock=time):
    """All dependencies are internal. The reservation service must share the manual ledger."""
    if config.enabled is not True or config.audited_public is not True:
        return "disabled"
    def verify():
        return validate_receipt(receipt,proof,key=config.issuer_key,issuer=config.issuer,owner=config.owner,
                           channel=config.channel,release=config.release,now=int(clock()),is_revoked=revoked)
    try:
        batch=verify()
        with stage_verified_item(verified=batch,item_id=item_id,root=config.media_root,name=name,metadata=metadata,now=int(clock())) as media:
            exact=json.loads(media.metadata_bytes)
            if (set(exact)!={"title","description","category_id","tags","made_for_kids","privacy_status","video_qc_passed","originality_reviewed"}
                or not isinstance(exact["title"],str) or not 1<=len(exact["title"])<=100
                or not isinstance(exact["description"],str) or len(exact["description"])>5000
                or not isinstance(exact["category_id"],str) or not re.fullmatch(r"[0-9]{1,3}",exact["category_id"])
                or type(exact["tags"]) is not list or len(exact["tags"])>30 or any(not isinstance(t,str) or len(t)>100 for t in exact["tags"])
                or type(exact["made_for_kids"]) is not bool):
                return "denied"
            ready=client.prepare_upload("",config.channel)
            if ready.channel_id!=config.channel:
                return "writer_mismatch"
            req=PlatformPublishRequest(platform=Platform.YOUTUBE,video_path=media.path,caption=exact["description"],
                         idempotency_key=item_id,human_approved=True,video_qc_passed=True,originality_reviewed=True,
                         publishing_enabled=True,access_token=ready.access_token,account_id=config.channel,
                         daily_limit=2,public_posting_audited=True,
                         metadata={"title":exact["title"],"category_id":exact["category_id"],"tags":exact["tags"],
                                   "made_for_kids":"true" if exact["made_for_kids"] else "false","privacy_status":"public"})
            if not evaluate_platform_publish_gates(req).allowed:
                return "denied"
            if verify()!=batch:
                return "denied"
            # Status check, revocation fence and insertion are responsibility of the durable reservation service.
            state=reservation.reserve(batch=batch,item_id=item_id,limit=2,now=int(clock()))
            if state!="reserved":
                return state
            try:
                verify()
            except (OSError,ValueError):
                reservation.finish(item_id,"CANCELED_BEFORE_SEND",None)
                return "canceled"
            remote=None
            try:
                ans=client.publish_video(req,prepared=ready)
                remote=ans.remote_id
                if not isinstance(remote,str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}",remote):
                    remote=None
                status="UNKNOWN"
                if ans.ok is True and ans.status=="CONFIRMED" and remote is not None:
                    readback=check_recorded_public(ready.service.videos(),recorded_id=remote,expected_channel=config.channel)
                    if readback is Readback.CONFIRMED:
                        status="CONFIRMED"
            except Exception:
                status="UNKNOWN"
            # No retry on uncertainty. A failed ledger write leaves the reservation pending.
            try:
                reservation.finish(item_id,status,remote)
            except Exception:
                return "reconciliation_required"
            return status.lower()
    except (ValueError,RuntimeError,OSError,TypeError):
        return "denied"
