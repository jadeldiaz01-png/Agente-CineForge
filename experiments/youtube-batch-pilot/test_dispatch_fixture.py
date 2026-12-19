from copy import deepcopy
from hashlib import sha256
from tempfile import TemporaryDirectory
from pathlib import Path
import sqlite3,unittest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from dispatch_fixture import canonical,run_fixture
class TestDispatch(unittest.TestCase):
    def setUp(self):
        d=TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.db=Path(d.name)/"fixture.db"
        with sqlite3.connect(self.db) as c:
            c.executescript("CREATE TABLE youtube_uploads(idempotency_key TEXT PRIMARY KEY,channel_id TEXT,created_at TEXT,status TEXT,video_id TEXT);CREATE TABLE batch_map(batch TEXT,item TEXT PRIMARY KEY);")
        self.key=Ed25519PrivateKey.generate();self.video=[b"a",b"b"]
        self.meta=[dict(title="Clip "+x,privacy_status="public",rights_reviewed=True,qc_passed=True) for x in ["A","B"]]
        self.p=dict(purpose="cineforge.staging.dry_run",version=1,channel="fixture",release="a"*40,lot="b"*32,max_attempts=2,issued=100,expires=220,items=[
            dict(item=str(j+1)*32,sha256=sha256(v).hexdigest(),length=len(v),metadata=self.meta[j],not_before=110+10*j) for j,v in enumerate(self.video)])
    def send(self,j=0,*, payload=None, **kw):
        p=payload or self.p
        args=dict(pinned_key=self.key.public_key(),payload=p,proof=self.key.sign(canonical(p)),item_id=str(j+1)*32,video_bytes=self.video[j],metadata=self.meta[j],expected_channel="fixture",expected_release="a"*40,now=130,fixture_result="CONFIRMED")
        return run_fixture(self.db,**(args|kw))
    def count(self):
        with sqlite3.connect(self.db) as c:return c.execute("SELECT count(*) FROM youtube_uploads").fetchone()[0]
    def test_two_in_order(self):
        self.assertEqual(self.send(1),"waiting_for_previous")
        self.assertEqual(self.send(0),"simulated_confirmed")
        self.assertEqual(self.send(1),"simulated_confirmed")
        self.assertEqual(self.count(),2)
    def test_uncertain_pauses(self):
        self.assertEqual(self.send(fixture_result="UNKNOWN"),"simulated_unknown")
        self.assertEqual(self.send(1),"paused_for_reconciliation")
        self.assertEqual(self.send(0),"already_reserved")
        self.assertEqual(self.count(),1)
    def test_changed_or_expired_no_write(self):
        for options in (dict(video_bytes=b"changed"),dict(metadata=dict(self.meta[0],title="changed")),dict(expected_channel="other"),dict(expected_release="c"*40),dict(now=220),dict(proof=b"x"*64)):
            self.assertEqual(self.send(**options),"denied")
        self.assertEqual(self.count(),0)
    def test_purpose_separation(self):
        p=deepcopy(self.p);p["purpose"]="youtube.public_upload"
        self.assertEqual(self.send(payload=p),"denied")
        self.assertEqual(self.count(),0)
    def test_not_due(self):
        self.assertEqual(self.send(1,now=119),"not_due")
        self.assertEqual(self.count(),0)
if __name__=="__main__":unittest.main()
