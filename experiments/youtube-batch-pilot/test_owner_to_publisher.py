"""Offline owner decision, real sealed-file adapter, shared ledger and fake SDK."""
from datetime import datetime,timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3,unittest
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from capacity import reserve
from test_real_publisher import provider_fixture
from meta_facebook_mcp_publisher.youtube_approval import sealed_copy
try:
    from meta_facebook_mcp_publisher.youtube_batch_approval import canonical,matches_item,validate_receipt
    from meta_facebook_mcp_publisher.youtube_batch_issuer import BatchIssuer
except ModuleNotFoundError:
    from youtube_batch_approval import canonical,matches_item,validate_receipt
    from youtube_batch_issuer import BatchIssuer

class EndToEnd(unittest.TestCase):
    def setUp(self):
        scratch=TemporaryDirectory();self.addCleanup(scratch.cleanup)
        self.root=Path(scratch.name)
        self.k=Ed25519PrivateKey.generate()
        self.identity=dict(issuer="fixture-issuer",owner="fixture-owner",channel="fixture-channel",release="a"*40)
        self.issuer=BatchIssuer(self.root/"approvals.sqlite",**self.identity,public_key=self.k.public_key(),sign=self.k.sign)
        self.db=self.root/"ledger.sqlite"
        with sqlite3.connect(self.db) as c:
            c.executescript("CREATE TABLE youtube_uploads(idempotency_key TEXT PRIMARY KEY,channel_id TEXT,created_at TEXT,status TEXT,video_id TEXT); CREATE TABLE batch_map(batch TEXT NOT NULL,item TEXT PRIMARY KEY);")
        self.metadata=[];self.media=[];items=[]
        for idx,name in enumerate(("A","B")):
            meta=dict(title="Fixture "+name,description="synthetic",privacy_status="public",originality_reviewed=True,video_qc_passed=True)
            file=self.root/(name+".mp4");data=("fixture-bytes-"+name).encode();file.write_bytes(data)
            self.metadata.append(meta);self.media.append(file)
            items.append(dict(id=str(idx+1)*32,sha256=sha256(data).hexdigest(),bytes=len(data),not_before=110+idx,metadata_sha256=sha256(canonical(meta)).hexdigest()))
        self.manifest=dict(batch="b"*32,not_after=230,items=items)
    def approve(self,decision="approve"):
        nonce=self.issuer.view(verified_owner=self.identity["owner"],manifest=self.manifest,now=100)
        return self.issuer.decide(verified_owner=self.identity["owner"],nonce=nonce,manifest=self.manifest,decision=decision,now=101)
    def dispatch(self,receipt,idx,visibility="public"):
        if receipt is None:return "denied"
        now=120
        try:
            b=validate_receipt(*receipt,key=self.k.public_key(),**self.identity,now=now,is_revoked=self.issuer.is_revoked)
        except ValueError:return "denied"
        item=b.items[idx];meta=self.metadata[idx]
        with sealed_copy(self.media[idx]) as (path,digest,size):
            if not matches_item(item,file_sha256=digest,file_bytes=size,metadata=meta,now=now,expires=b.expires):
                return "denied"
            state=reserve(self.db,channel=b.channel,batch=b.batch,ordered_ids=[i.id for i in b.items],
              item=item.id,now=datetime.fromtimestamp(now,timezone.utc))
            if state!="reserved":return state
            if self.issuer.is_revoked(b.batch):
                status,remote_id="CANCELED_BEFORE_SEND",None
            else:
                answer=provider_fixture(path,dict(meta,qc_passed=True,rights_reviewed=True),b.channel,visibility)
                status,remote_id=answer.status,answer.remote_id
            with sqlite3.connect(self.db) as c:
                c.execute("UPDATE youtube_uploads SET status=?,video_id=? WHERE idempotency_key=? AND status='IN_PROGRESS'",(status,remote_id,item.id))
            return status
    def rows(self):
        with sqlite3.connect(self.db) as c:return c.execute("SELECT count(*) FROM youtube_uploads").fetchone()[0]
    def test_two_ordered(self):
        receipt=self.approve()
        self.assertEqual(self.dispatch(receipt,1),"waiting_for_previous")
        self.assertEqual(self.dispatch(receipt,0),"CONFIRMED")
        self.assertEqual(self.dispatch(receipt,1),"CONFIRMED")
        self.assertEqual(self.dispatch(receipt,1),"already_reserved")
        self.assertEqual(self.rows(),2)
    def test_unknown_readback_pauses(self):
        receipt=self.approve()
        self.assertEqual(self.dispatch(receipt,0,"private"),"UNKNOWN")
        self.assertEqual(self.dispatch(receipt,1),"paused_for_reconciliation")
        self.assertEqual(self.rows(),1)
    def test_reject_and_changed_files(self):
        receipt=self.approve("reject")
        self.assertEqual(self.dispatch(receipt,0),"denied")
        self.assertEqual(self.rows(),0)
    def test_altered_after_click(self):
        receipt=self.approve();self.media[0].write_bytes(b"changed since view")
        self.assertEqual(self.dispatch(receipt,0),"denied")
        self.assertEqual(self.rows(),0)
    def test_revocation_prevents_next(self):
        receipt=self.approve()
        self.assertEqual(self.dispatch(receipt,0),"CONFIRMED")
        self.issuer.revoke(verified_owner=self.identity["owner"],lot=self.manifest["batch"])
        self.assertEqual(self.dispatch(receipt,1),"denied")
        self.assertEqual(self.rows(),1)
if __name__=="__main__":unittest.main()
