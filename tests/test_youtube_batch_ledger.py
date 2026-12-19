from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3,unittest
try:
    from meta_facebook_mcp_publisher.youtube_batch_approval import Item,VerifiedBatch
    from meta_facebook_mcp_publisher.youtube_batch_ledger import SharedBatchLedger
except ModuleNotFoundError:
    from youtube_batch_approval import Item,VerifiedBatch
    from youtube_batch_ledger import SharedBatchLedger
class Cases(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup)
        self.path=Path(t.name).resolve()/"fixtures.sqlite"
        with sqlite3.connect(self.path) as c:
            c.execute("CREATE TABLE youtube_uploads(idempotency_key TEXT PRIMARY KEY,channel_id TEXT NOT NULL,created_at TEXT NOT NULL,status TEXT NOT NULL,video_id TEXT)")
        self.ledger=SharedBatchLedger(self.path);self.ledger.migrate()
        self.item=["1"*32,"2"*32]
        self.b=VerifiedBatch("3"*32,"fixture","channel","a"*40,200,tuple(Item(x,"b"*64,4,100,"c"*64) for x in self.item))
    def reserve(self,i=0,**extra):
        return self.ledger.reserve(**(dict(batch=self.b,item_id=self.item[i],limit=2,now=120)|extra))
    def test_sequential_and_no_retry(self):
        self.assertEqual(self.reserve(1),"waiting_for_previous")
        self.assertEqual(self.reserve(),"reserved")
        self.assertEqual(self.reserve(1),"paused_for_reconciliation")
        self.ledger.finish(self.item[0],"CONFIRMED","fixtureID01")
        self.assertEqual(self.reserve(1),"reserved")
        self.assertEqual(self.reserve(1),"already_reserved")
    def test_same_manifest_only(self):
        self.assertEqual(self.reserve(),"reserved")
        self.ledger.finish(self.item[0],"CONFIRMED","fixtureID01")
        other=replace(self.b,expires=201)
        self.assertEqual(self.reserve(1,batch=other),"denied")
    def test_manual_uncertain_blocks_batch_and_finish_only_owned(self):
        with sqlite3.connect(self.path) as c:c.execute("INSERT INTO youtube_uploads VALUES(?,?,?,'UNKNOWN',NULL)",("manual","channel",datetime.fromtimestamp(110,timezone.utc).isoformat()))
        self.assertEqual(self.reserve(),"paused_for_reconciliation")
        with self.assertRaises(ValueError):self.ledger.finish("manual","CONFIRMED","fixtureID01")
    def test_terminal_state_is_compare_and_set(self):
        self.reserve();self.ledger.finish(self.item[0],"UNKNOWN",None)
        with self.assertRaises(ValueError):self.ledger.finish(self.item[0],"CONFIRMED","fixtureID01")
    def test_concurrent(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes=list(pool.map(lambda _:self.reserve(),range(8)))
        self.assertEqual(outcomes.count("reserved"),1)
        self.assertEqual(outcomes.count("already_reserved"),7)
if __name__=="__main__":unittest.main()
