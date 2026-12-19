"""Laboratory candidate: transactional admission; no credentials or publisher."""
import re,sqlite3
from contextlib import closing
from datetime import datetime,timedelta,timezone

ALLOWED=(2,4,5,6)

def ceiling(deployment_value, approved_value):
    if type(deployment_value) is not int or deployment_value not in ALLOWED:
        raise ValueError("invalid staged ceiling")
    if type(approved_value) is not int or approved_value not in ALLOWED or approved_value>deployment_value:
        raise ValueError("exceeds reviewed deployment")
    return approved_value

def reserve(db_path, *, channel, batch, ordered_ids, item, approved_cap=2, deployment_cap=2, now=None):
    cap=ceiling(deployment_cap,approved_cap)
    if not channel or not re.fullmatch(r"[a-f0-9]{32}",batch): raise ValueError("invalid batch")
    if not 1<=len(ordered_ids)<=cap or len(set(ordered_ids))!=len(ordered_ids) or any(not re.fullmatch(r"[a-f0-9]{32}",i) for i in ordered_ids):
        raise ValueError("invalid approved manifest")
    if item not in ordered_ids: raise ValueError("item not approved")
    pos=ordered_ids.index(item)
    now=now or datetime.now(timezone.utc)
    cutoff=(now-timedelta(hours=24)).isoformat()
    with closing(sqlite3.connect(db_path, timeout=10)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        status=db.execute("SELECT status FROM youtube_uploads WHERE idempotency_key=?",(item,)).fetchone()
        if status: return "already_reserved"
        uncertain=db.execute("""SELECT 1 FROM youtube_uploads WHERE channel_id=?
                                AND status IN ('UNKNOWN','IN_PROGRESS') LIMIT 1""",(channel,)).fetchone()
        if uncertain:return "paused_for_reconciliation"
        if pos:
            for previous in ordered_ids[:pos]:
                match=db.execute("""SELECT u.status,u.video_id FROM youtube_uploads u
                  JOIN batch_map b ON b.item=u.idempotency_key
                  WHERE b.batch=? AND u.idempotency_key=? AND u.channel_id=?""",(batch,previous,channel)).fetchone()
                if not match or match[0]!="CONFIRMED" or not match[1]:return "waiting_for_previous"
        n=db.execute("SELECT count(*) FROM youtube_uploads WHERE channel_id=? AND created_at>=?",(channel,cutoff)).fetchone()[0]
        if n>=cap:return "daily_cap"
        db.execute("INSERT INTO youtube_uploads VALUES (?,?,?,'IN_PROGRESS',NULL)",(item,channel,now.isoformat()))
        db.execute("INSERT INTO batch_map VALUES (?,?)",(batch,item))
        return "reserved"
