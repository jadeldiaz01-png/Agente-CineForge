"""Lab-only receipt-to-queue integration. No YouTube or network transport."""
import hashlib,json,re,sqlite3
from contextlib import closing
from datetime import datetime,timezone
from cryptography.exceptions import InvalidSignature
from capacity import reserve

def canonical(value):
    return json.dumps(value,ensure_ascii=True,separators=(",",":"),sort_keys=True,allow_nan=False).encode()

def run_fixture(db, *, pinned_key, payload, proof, item_id, video_bytes, metadata,
                expected_channel, expected_release, now, fixture_result):
    # Only an isolated fixture result is available, not a provider callback.
    if fixture_result not in {"CONFIRMED","UNKNOWN"} or len(proof)!=64:
        return "denied"
    try:
        pinned_key.verify(proof,canonical(payload))
        if (set(payload)!={"purpose","version","channel","release","lot","max_attempts","issued","expires","items"}
            or payload["purpose"]!="cineforge.staging.dry_run" or payload["version"]!=1
            or payload["channel"]!=expected_channel or payload["release"]!=expected_release
            or not re.fullmatch(r"[a-f0-9]{40}",expected_release)
            or type(payload["issued"]) is not int or type(payload["expires"]) is not int
            or not payload["issued"]<=now<payload["expires"]<=payload["issued"]+1800
            or not 1<=len(payload["items"])<=2 or payload["max_attempts"]!=2):
            return "denied"
        found=[]
        for i in payload["items"]:
            if set(i)!={"item","sha256","length","metadata","not_before"}:
                return "denied"
            if type(i["not_before"]) is not int or not payload["issued"]<=i["not_before"]<payload["expires"]:
                return "denied"
            if i["item"]==item_id:found.append(i)
        if len(found)!=1: return "denied"
        i=found[0]
        if (i["metadata"]!=metadata or metadata["privacy_status"]!="public"
            or metadata["rights_reviewed"] is not True or metadata["qc_passed"] is not True
            or i["sha256"]!=hashlib.sha256(video_bytes).hexdigest() or i["length"]!=len(video_bytes)):
            return "denied"
        if now<i["not_before"]:return "not_due"
        decision=reserve(db,channel=expected_channel,batch=payload["lot"],ordered_ids=[x["item"] for x in payload["items"]],
            item=item_id,approved_cap=payload["max_attempts"],deployment_cap=2,now=datetime.fromtimestamp(now,timezone.utc))
    except (InvalidSignature,KeyError,TypeError,ValueError):
        return "denied"
    if decision!="reserved":return decision
    with closing(sqlite3.connect(db)) as conn,conn:
        conn.execute("UPDATE youtube_uploads SET status=?,video_id=? WHERE idempotency_key=? AND status='IN_PROGRESS'",
            (fixture_result,"fixture-"+item_id[:4] if fixture_result=="CONFIRMED" else None,item_id))
    return "simulated_"+fixture_result.lower()
