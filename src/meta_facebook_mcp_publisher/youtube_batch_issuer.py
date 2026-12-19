"""Receipt issuer boundary. No YouTube credentials, HTTP listener, or uploader."""
from __future__ import annotations
from contextlib import closing
from hashlib import sha256
import json,secrets,sqlite3
from typing import Callable
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

try:
    from .youtube_batch_approval import ACTION, canonical, validate_receipt
except ImportError:
    if __package__: raise
    from youtube_batch_approval import ACTION, canonical, validate_receipt

class BatchIssuer:
    def __init__(self,path,*,owner,issuer,channel,release,public_key:Ed25519PublicKey,sign:Callable[[bytes], bytes]):
        # Construct under dedicated service custody; sign can be a hardware/Transit-backed adapter.
        self.path,self.owner,self.issuer,self.channel,self.release=path,owner,issuer,channel,release
        self.public_key,self.sign=public_key,sign
        with closing(self._db()) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS approval_views(
                nonce TEXT PRIMARY KEY, owner TEXT NOT NULL, digest TEXT NOT NULL,
                lot TEXT NOT NULL, until INTEGER NOT NULL, spent INTEGER NOT NULL DEFAULT 0)""")
            db.execute("""CREATE TABLE IF NOT EXISTS approval_decisions(
                lot TEXT PRIMARY KEY, state TEXT NOT NULL, payload BLOB, signature BLOB)""")
    def _db(self):
        return sqlite3.connect(self.path,timeout=10)
    def _claims(self,manifest,now):
        if set(manifest)!={"batch","items","not_after"} or type(manifest["not_after"]) is not int:
            raise ValueError("Invalid manifest.")
        return dict(action=ACTION,issuer=self.issuer,owner=self.owner,channel=self.channel,
                    release=self.release,batch=manifest["batch"],iat=now,exp=manifest["not_after"],items=manifest["items"])
    def view(self,*,verified_owner,manifest,now):
        """Auth is upstream, from a validated application assertion, never an HTTP input field."""
        if verified_owner!=self.owner or not self.owner:
            raise ValueError("Denied.")
        data=canonical(manifest)
        if len(data)>30000: raise ValueError("Invalid manifest.")
        # Validate obvious shape at view time without invoking the signer.
        claims=self._claims(manifest,now)
        if not now<claims["exp"]<=now+1800: raise ValueError("Invalid window.")
        nonce=secrets.token_urlsafe(32)
        with closing(self._db()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM approval_views WHERE until<=?",(now,))
            if db.execute("SELECT count(*) FROM approval_views").fetchone()[0]>=32: raise ValueError("Too many views.")
            if db.execute("SELECT 1 FROM approval_decisions WHERE lot=?",(claims["batch"],)).fetchone(): raise ValueError("Already decided.")
            db.execute("INSERT INTO approval_views VALUES(?,?,?,?,?,0)",(nonce,verified_owner,sha256(data).hexdigest(),claims["batch"],min(claims["exp"],now+180)))
        return nonce
    def decide(self,*,verified_owner,nonce,manifest,decision,now):
        if verified_owner!=self.owner or decision not in {"approve","reject"}: raise ValueError("Denied.")
        data=canonical(manifest)
        if len(data)>30000: raise ValueError("Invalid manifest.")
        document=self._claims(manifest,now)
        with closing(self._db()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            view=db.execute("SELECT owner,digest,lot,until,spent FROM approval_views WHERE nonce=?",(nonce,)).fetchone()
            if (not view or view[0]!=verified_owner or view[1]!=sha256(data).hexdigest()
                or view[2]!=document["batch"] or view[3]<=now or view[4]):
                raise ValueError("Approval view missing, changed or expired.")
            if db.execute("SELECT 1 FROM approval_decisions WHERE lot=?",(document["batch"],)).fetchone():
                raise ValueError("Already decided.")
            raw=proof=None
            if decision=="approve":
                raw=canonical(document);proof=self.sign(raw)
                validate_receipt(raw,proof,key=self.public_key,issuer=self.issuer,owner=self.owner,channel=self.channel,
                                 release=self.release,now=now,is_revoked=lambda _:False)
            db.execute("INSERT INTO approval_decisions VALUES (?,?,?,?)",(document["batch"],decision,raw,proof))
            db.execute("UPDATE approval_views SET spent=1 WHERE nonce=?",(nonce,))
            return (raw,proof) if decision=="approve" else None
    def revoke(self,*,verified_owner,lot):
        if verified_owner!=self.owner:raise ValueError("Denied.")
        with closing(self._db()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""INSERT INTO approval_decisions VALUES(?,'revoked',NULL,NULL)
                       ON CONFLICT(lot) DO UPDATE SET state='revoked',payload=NULL,signature=NULL""",(lot,))
    def is_revoked(self,batch):
        with closing(self._db()) as db:
            row=db.execute("SELECT state FROM approval_decisions WHERE lot=?",(batch,)).fetchone()
        return not row or row[0]!="approve"
