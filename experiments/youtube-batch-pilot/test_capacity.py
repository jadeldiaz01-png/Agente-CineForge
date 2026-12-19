import sqlite3,unittest,tempfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from capacity import reserve
class T(unittest.TestCase):
    ids=["1"*32,"2"*32]
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);self.db=Path(d.name)/"ledger"
        with sqlite3.connect(self.db) as c:
            c.executescript("CREATE TABLE youtube_uploads(idempotency_key TEXT PRIMARY KEY,channel_id TEXT,created_at TEXT,status TEXT,video_id TEXT); CREATE TABLE batch_map(batch TEXT NOT NULL,item TEXT PRIMARY KEY);")
    def take(self,item,**attrs):
        return reserve(self.db,**(dict(channel="fixture",batch="a"*32,ordered_ids=self.ids,item=item)|attrs))
    def state(self,item,status):
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE youtube_uploads SET status=?,video_id=? WHERE idempotency_key=?",(status,"fixture-video" if status=="CONFIRMED" else None,item))
    def test_two_same_day_and_exact_order(self):
        self.assertEqual(self.take(self.ids[1]),"waiting_for_previous")
        self.assertEqual(self.take(self.ids[0]),"reserved")
        self.assertEqual(self.take(self.ids[1]),"paused_for_reconciliation")
        self.state(self.ids[0],"CONFIRMED")
        self.assertEqual(self.take(self.ids[1]),"reserved")
        self.state(self.ids[1],"CONFIRMED")
        self.assertEqual(self.take("3"*32,ordered_ids=["3"*32],batch="b"*32),"daily_cap")
    def test_unknown_pause(self):
        self.take(self.ids[0]); self.state(self.ids[0],"UNKNOWN")
        self.assertEqual(self.take(self.ids[1]),"paused_for_reconciliation")
        self.assertEqual(self.take(self.ids[0]),"already_reserved")
    def test_simultaneous(self):
        with ThreadPoolExecutor(max_workers=10) as pool:
            self.assertEqual(list(pool.map(self.take,[self.ids[0]]*10)).count("reserved"),1)
    def test_bounds(self):
        for n in (0,4,6,7,True):
            with self.subTest(n=n),self.assertRaises(ValueError):self.take(self.ids[0],approved_cap=n)
        self.assertEqual(self.take(self.ids[0],approved_cap=4,deployment_cap=4),"reserved")
    def test_cannot_substitute_batch(self):
        self.take(self.ids[0]);self.state(self.ids[0],"CONFIRMED")
        self.assertEqual(self.take(self.ids[1],batch="b"*32),"waiting_for_previous")
if __name__=="__main__":unittest.main()
