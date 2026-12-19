import ast,hashlib, os,sqlite3,unittest
from datetime import datetime,timezone,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from concurrent.futures import ThreadPoolExecutor
from capacity import reserve
from migration import add_batch_map

def legacy_from_source():
    names={"_ledger_path","_open_ledger","_reserve_attempt","_finish_attempt"}
    file=Path(__file__).resolve().parents[2]/"src/meta_facebook_mcp_publisher/youtube_mcp_server.py"
    source=(file if file.is_file() else Path("source.py")).read_bytes()
    if hashlib.sha1(b"blob "+str(len(source)).encode()+bytes([0])+source).hexdigest()!="14698247b9a5c3a0e54c762244e1a4d456432948":
        raise AssertionError("unexpected version of the legacy ledger")
    tree=ast.parse(source)
    scope=globals().copy()
    exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names],type_ignores=[]),"<exact-legacy>","exec"),scope)
    return scope["_reserve_attempt"],scope["_finish_attempt"]

class Cases(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup)
        self.path=(Path(t.name)/"test.db").resolve();self.path.touch()
        self.addCleanup(os.environ.pop,"YOUTUBE_LEDGER_PATH",None)
        os.environ["YOUTUBE_LEDGER_PATH"]=str(self.path)
        self.manual,self.finish=legacy_from_source()
        self.now=datetime.now(timezone.utc)
    def migrate(self):
        self.manual("1"*32,"channel",1);self.finish("1"*32,"CONFIRMED","fixture")
        add_batch_map(self.path)
    def batch(self):
        return reserve(self.path,channel="channel",batch="b"*32,ordered_ids=["2"*32],item="2"*32,now=self.now+timedelta(seconds=1))
    def all_rows(self):
        with sqlite3.connect(self.path) as c:return c.execute("SELECT * FROM youtube_uploads ORDER BY idempotency_key").fetchall()
    def test_unrelated_schema_no_write(self):
        with sqlite3.connect(self.path) as c:c.execute("CREATE TABLE youtube_uploads (a TEXT)")
        with self.assertRaises(ValueError):add_batch_map(self.path)
        with sqlite3.connect(self.path) as c:self.assertFalse(c.execute("SELECT 1 FROM sqlite_master WHERE name='batch_map'").fetchone())
    def test_existing_consumes_one_of_two(self):
        self.migrate();original=self.all_rows()[0]
        self.assertEqual(self.batch(),"reserved")
        add_batch_map(self.path)
        self.assertEqual(len(self.all_rows()),2)
        self.assertEqual(self.all_rows()[0],original)
        with self.assertRaises(ValueError):self.manual("3"*32,"channel",1)
    def test_uncertain_manual_pauses_batch(self):
        self.manual("1"*32,"channel",1);self.finish("1"*32,"UNKNOWN",None)
        add_batch_map(self.path)
        self.assertEqual(self.batch(),"paused_for_reconciliation")
        self.assertEqual(len(self.all_rows()),1)
    def test_rollback_binary_preserves_rows_and_limit(self):
        self.migrate()
        self.assertEqual(self.batch(),"reserved")
        # Older binary has no knowledge of batch_map but sees the same reservations.
        older,_=legacy_from_source()
        with self.assertRaises(ValueError):older("3"*32,"channel",1)
        self.assertEqual(len(self.all_rows()),2)
if __name__=="__main__":unittest.main()
