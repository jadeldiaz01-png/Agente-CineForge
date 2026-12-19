"""Batch reservation on the same protected SQLite ledger as the manual uploader."""
from contextlib import closing
from dataclasses import asdict
from datetime import datetime,timedelta,timezone
from hashlib import sha256
from pathlib import Path
import re,sqlite3

try:
    from .youtube_batch_approval import VerifiedBatch, canonical
except ImportError:
    if __package__: raise
    from youtube_batch_approval import VerifiedBatch, canonical

class SharedBatchLedger:
    def __init__(self,path:Path):
        self.path=path
    def _open(self):
        path=self.path
        if not path.is_absolute() or path.resolve()!=path or not path.is_file():
            raise ValueError("Protected ledger unavailable.")
        return sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,timeout=10)
    def migrate(self):
        with closing(self._open()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            existing=db.execute("PRAGMA table_info(youtube_uploads)").fetchall()
            if tuple(c[1] for c in existing)!=("idempotency_key","channel_id","created_at","status","video_id") or existing[0][5]!=1:
                raise ValueError("Unsupported existing ledger.")
            db.execute("""CREATE TABLE IF NOT EXISTS youtube_batch_attempts(
                          item_id TEXT PRIMARY KEY NOT NULL, batch_id TEXT NOT NULL,
                          manifest_digest TEXT NOT NULL, position INTEGER NOT NULL,
                          UNIQUE(batch_id,position))""")
            rows=db.execute("PRAGMA table_info(youtube_batch_attempts)").fetchall()
            if tuple((c[1],c[3],c[5]) for c in rows)!=(("item_id",1,1),("batch_id",1,0),("manifest_digest",1,0),("position",1,0)):
                raise ValueError("Unsupported batch ledger.")
    def reserve(self,*,batch:VerifiedBatch,item_id:str,limit:int,now:int):
        if type(limit) is not int or limit!=2 or not 1<=len(batch.items)<=limit:
            raise ValueError("Pilot limit mismatch.")
        ids=[i.id for i in batch.items]
        if item_id not in ids or len(ids)!=len(set(ids)) or type(now) is not int or now>=batch.expires:
            return "denied"
        position=ids.index(item_id)
        if now<batch.items[position].not_before:
            return "not_due"
        instant=datetime.fromtimestamp(now,timezone.utc)
        cutoff=(instant-timedelta(hours=24)).isoformat()
        digest=sha256(canonical(asdict(batch))).hexdigest()
        with closing(self._open()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM youtube_uploads WHERE idempotency_key=?",(item_id,)).fetchone():
                return "already_reserved"
            old=db.execute("SELECT DISTINCT manifest_digest FROM youtube_batch_attempts WHERE batch_id=?",(batch.batch,)).fetchall()
            if old and old!=[(digest,)]:return "denied"
            if db.execute("""SELECT 1 FROM youtube_uploads WHERE channel_id=? AND
                          status IN ('UNKNOWN','IN_PROGRESS') LIMIT 1""",(batch.channel,)).fetchone():
                return "paused_for_reconciliation"
            parents=db.execute("""SELECT a.item_id,u.status,u.video_id FROM youtube_batch_attempts AS a
                      JOIN youtube_uploads AS u ON u.idempotency_key=a.item_id
                      WHERE a.batch_id=? AND a.manifest_digest=? AND a.position<? AND u.channel_id=?
                      ORDER BY a.position""",(batch.batch,digest,position,batch.channel)).fetchall()
            if [r[0] for r in parents]!=ids[:position] or any(r[1]!="CONFIRMED" or not r[2] for r in parents):
                return "waiting_for_previous"
            count=db.execute("SELECT count(*) FROM youtube_uploads WHERE channel_id=? AND created_at>=?",(batch.channel,cutoff)).fetchone()[0]
            if count>=limit:return "daily_cap"
            db.execute("INSERT INTO youtube_uploads VALUES (?,?,?,'IN_PROGRESS',NULL)",(item_id,batch.channel,instant.isoformat()))
            db.execute("INSERT INTO youtube_batch_attempts VALUES (?,?,?,?)",(item_id,batch.batch,digest,position))
            return "reserved"
    def finish(self,item_id:str,status:str,video_id:str|None):
        if (status not in {"CONFIRMED","UNKNOWN","CANCELED_BEFORE_SEND"}
                or (video_id is not None and not re.fullmatch(r"[A-Za-z0-9_-]{11}",video_id))
                or (status=="CONFIRMED" and video_id is None)
                or (status=="CANCELED_BEFORE_SEND" and video_id is not None)):
            raise ValueError("Invalid final state.")
        with closing(self._open()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            count=db.execute("""UPDATE youtube_uploads SET status=?,video_id=? WHERE idempotency_key=?
                             AND status='IN_PROGRESS' AND EXISTS(SELECT 1 FROM youtube_batch_attempts WHERE item_id=?)""",
                             (status,video_id,item_id,item_id)).rowcount
            if count!=1:raise ValueError("Missing reservation or terminal state.")

    def reconcile(self, *, item_id: str, channel: str, read_public):
        """Confirm an unresolved batch row, never reserve or re-send an upload."""
        with closing(self._open()) as db:
            row=db.execute("""SELECT u.video_id FROM youtube_uploads AS u
                            JOIN youtube_batch_attempts AS a ON u.idempotency_key=a.item_id
                            WHERE u.idempotency_key=? AND u.channel_id=? AND u.status='UNKNOWN'""",(item_id,channel)).fetchone()
        if not row or not isinstance(row[0],str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}",row[0]):
            return "hold"
        video_id=row[0]
        try:
            if read_public(video_id,channel) is not True:
                return "hold"
        except Exception:
            return "hold"
        with closing(self._open()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            updated=db.execute("""UPDATE youtube_uploads SET status='CONFIRMED'
                WHERE idempotency_key=? AND channel_id=? AND video_id=? AND status='UNKNOWN'
                AND EXISTS(SELECT 1 FROM youtube_batch_attempts WHERE item_id=?)""",(item_id,channel,video_id,item_id)).rowcount
            return "confirmed" if updated==1 else "hold"
