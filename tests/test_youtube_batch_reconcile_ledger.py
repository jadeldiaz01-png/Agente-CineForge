import sqlite3
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock
from meta_facebook_mcp_publisher.youtube_batch_ledger import SharedBatchLedger
from meta_facebook_mcp_publisher.youtube_batch_approval import Item,VerifiedBatch

class Cases(TestCase):
    def setUp(self):
        d=TemporaryDirectory();self.addCleanup(d.cleanup)
        self.path=Path(d.name).resolve()/"ledger"
        with sqlite3.connect(self.path) as c:
            c.execute("CREATE TABLE youtube_uploads(idempotency_key TEXT PRIMARY KEY,channel_id TEXT NOT NULL,created_at TEXT NOT NULL,status TEXT NOT NULL,video_id TEXT)")
        self.l=SharedBatchLedger(self.path);self.l.migrate()
        self.a,self.b="1"*32,"2"*32
        self.batch=VerifiedBatch("b"*32,"issuer","chan","a"*40,240,tuple(Item(i,"d"*64,8,100,"e"*64) for i in (self.a,self.b)))
        self.l.reserve(batch=self.batch,item_id=self.a,limit=2,now=110)
    def test_pending_then_confirm_exact(self):
        self.l.finish(self.a,"UNKNOWN","fixtureID01")
        self.assertEqual(self.l.reconcile(item_id=self.a,channel="chan",read_public=lambda *args:False),"hold")
        self.assertEqual(self.l.reserve(batch=self.batch,item_id=self.b,limit=2,now=120),"paused_for_reconciliation")
        reader=Mock(return_value=True)
        self.assertEqual(self.l.reconcile(item_id=self.a,channel="chan",read_public=reader),"confirmed")
        reader.assert_called_once_with("fixtureID01","chan")
        self.assertEqual(self.l.reserve(batch=self.batch,item_id=self.b,limit=2,now=121),"reserved")
    def test_no_id_no_query(self):
        self.l.finish(self.a,"UNKNOWN",None)
        fake=Mock()
        self.assertEqual(self.l.reconcile(item_id=self.a,channel="chan",read_public=fake),"hold")
        fake.assert_not_called()
    def test_compare_and_swap_protects_changed_id(self):
        self.l.finish(self.a,"UNKNOWN","fixtureID01")
        def other(id,chan):
            with sqlite3.connect(self.path) as c:c.execute("UPDATE youtube_uploads SET video_id='fixtureID02' WHERE idempotency_key=?",(self.a,))
            return True
        self.assertEqual(self.l.reconcile(item_id=self.a,channel="chan",read_public=other),"hold")
