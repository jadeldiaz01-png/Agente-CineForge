from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
try:
    from meta_facebook_mcp_publisher.youtube_batch_approval import ACTION,canonical
    from meta_facebook_mcp_publisher import youtube_batch_outbox as out
except ModuleNotFoundError:
    from youtube_batch_approval import ACTION,canonical
    import youtube_batch_outbox as out
class Cases(TestCase):
    def setUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name).resolve();self.inbox=self.root/"inbox";self.inbox.mkdir(mode=0o700)
        self.state=self.root/"state.sqlite";self.k=Ed25519PrivateKey.generate()
        self.own=dict(issuer="issuer",owner="owner",channel="channel",release="f"*40)
        self.ids=["1"*32,"2"*32];self.lot="b"*32
        self.meta=[dict(title=f"Fixture {i}",privacy_status="public") for i in (1,2)]
        self.entries={i:dict(name=f"fixture-{j}.mp4",metadata=self.meta[j]) for j,i in enumerate(self.ids)}
        receipt=canonical(dict(action=ACTION,**self.own,batch=self.lot,iat=100,exp=250,items=[
          dict(id=i,sha256="c"*64,bytes=11,not_before=110+j,metadata_sha256=sha256(canonical(self.meta[j])).hexdigest()) for j,i in enumerate(self.ids)]))
        with sqlite3.connect(self.state) as c:
            c.execute("CREATE TABLE approval_decisions(lot TEXT PRIMARY KEY,state TEXT,payload BLOB,signature BLOB)")
            c.execute("INSERT INTO approval_decisions VALUES(?,'approve',?,?)",(self.lot,receipt,self.k.sign(receipt)))
    def run_out(self):
        return out.enqueue_approved(state=self.state,inbox=self.inbox,lot=self.lot,entries=self.entries,key=self.k.public_key(),now=120,**self.own)
    def test_exact_replay_returns_without_overwrite(self):
        paths=self.run_out();first=(self.inbox/paths[0]).stat()
        self.assertEqual(self.run_out(),paths)
        self.assertEqual((self.inbox/paths[0]).stat().st_ino,first.st_ino)
        self.assertEqual(len(list(self.inbox.iterdir())),2)
    def test_interruption_before_second_then_retry(self):
        link=out.os.link
        def fail_second(src,dst,**kw):
            if dst.startswith("2"):raise OSError("fixture interruption")
            return link(src,dst,**kw)
        with patch.object(out.os,"link",side_effect=fail_second),self.assertRaises(OSError):self.run_out()
        self.assertEqual([x.name for x in self.inbox.iterdir()],[self.ids[0]+".json"])
        self.assertEqual(len(self.run_out()),2)
    def test_conflict_never_overwrites(self):
        path=self.inbox/(self.ids[0]+".json");path.write_bytes(b"conflicting")
        with self.assertRaises(ValueError):self.run_out()
        self.assertEqual(path.read_bytes(),b"conflicting")
    def test_changed_metadata_spawns_no_partial_lot(self):
        self.entries[self.ids[1]]["metadata"]={"title":"altered"}
        with self.assertRaises(ValueError):self.run_out()
        self.assertEqual(list(self.inbox.iterdir()),[])
    def test_revoked_rejects_all(self):
        with sqlite3.connect(self.state) as c:c.execute("UPDATE approval_decisions SET state='revoked'")
        with self.assertRaises(ValueError):self.run_out()
        self.assertEqual(list(self.inbox.iterdir()),[])
