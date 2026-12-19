"""Reconcile only the already recorded provider ID. This path never uploads."""
from __future__ import annotations
from enum import StrEnum
import re

class Readback(StrEnum):
    CONFIRMED = "confirmed_public"
    WAIT = "still_processing"
    HOLD = "unconfirmed"

FIELDS = "items(id,snippet(channelId),status(privacyStatus,uploadStatus),processingDetails(processingStatus))"

def check_recorded_public(videos, *, recorded_id: str | None, expected_channel: str) -> Readback:
    """videos must be the trusted authenticated writer's videos resource.
    A result without a recorded ID is not searchable by title and never releases a lot.
    """
    if not isinstance(recorded_id,str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}",recorded_id):
        return Readback.HOLD
    if not isinstance(expected_channel,str) or not expected_channel:
        return Readback.HOLD
    try:
        response=videos.list(part="snippet,status,processingDetails",id=recorded_id,fields=FIELDS).execute()
        items=response.get("items",[])
        if len(items)!=1:return Readback.HOLD
        entry=items[0]
        if entry["id"]!=recorded_id or entry["snippet"]["channelId"]!=expected_channel:
            return Readback.HOLD
        status=entry["status"];state=status.get("uploadStatus")
        processing=entry.get("processingDetails",{}).get("processingStatus")
        if status["privacyStatus"]!="public":
            return Readback.HOLD
        if state in {"deleted","failed","rejected"} or processing in {"terminated","failed"}:
            return Readback.HOLD
        if state=="processed" and processing=="succeeded":
            return Readback.CONFIRMED
        if state in {"uploaded","processed"} and processing in {"processing","succeeded",None}:
            return Readback.WAIT
    except Exception:
        # API failures or malformed/missing evidence never authorize a retry or confirmation.
        return Readback.HOLD
    return Readback.HOLD
