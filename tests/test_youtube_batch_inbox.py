import base64,json,sqlite3,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock,patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
from meta_facebook_mcp_publisher.youtube_batch_inbox import run_local_inbox
class Cases(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name).resolve()
        self.id="1"*32; self.name=self.id+".json"
        self.worker=Mock(return_value="fixture")
        self.client=Mock()
        self.release="a"*40
        self.env={"YOUTUBE_BATCH_WORKER_ENABLED":"true","YOUTUBE_MCP_PUBLIC_UPLOAD_ENABLED":"true","YOUTUBE_PUBLIC_POSTING_AUDITED":"true","CINEFORGE_RELEASE_SHA":self.release,"YOUTUBE_APPROVED_RELEASE_SHA":self.release,"YOUTUBE_BATCH_OWNER_SUB":"owner","YOUTUBE_BATCH_ISSUER":"issuer","YOUTUBE_CHANNEL_ID":"channel"}
        names={"YOUTUBE_BATCH_ISSUER_PUBLIC_KEY_FILE":"issuer.pem","YOUTUBE_OWNER_APPROVAL_PUBLIC_KEY_FILE":"manual.pem","YOUTUBE_BATCH_ISSUER_STATE_RO":"approval.sqlite","YOUTUBE_LEDGER_PATH":"uploads.sqlite","YOUTUBE_BATCH_INBOX":"inbox","YOUTUBE_ALLOWED_VIDEO_DIR":"media"}
        for k,n in names.items():self.env[k]=str(self.root/n)
        for n in ("inbox","media"):(self.root/n).mkdir(mode=0o700)
        for name in ("issuer.pem","manual.pem"):
            (self.root/name).write_bytes(Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.PEM,PublicFormat.SubjectPublicKeyInfo))
        (self.root/"uploads.sqlite").touch()
        self.raw=b'{"fixture":"receipt"}';self.proof=b"x"*64
        self.file=self.root/"inbox"/self.name
        self.file.write_text(json.dumps(dict(receipt=base64.b64encode(self.raw).decode(),proof=base64.b64encode(self.proof).decode(),item_id=self.id,media_name="fixture.mp4",metadata={})))
        with sqlite3.connect(self.root/"approval.sqlite") as db:
            db.execute("CREATE TABLE approval_decisions(lot TEXT PRIMARY KEY,state TEXT,payload BLOB,signature BLOB)")
            db.execute("INSERT INTO approval_decisions VALUES('lot','approve',?,?)",(self.raw,self.proof))
    def act(self,**overrides):
        with patch("meta_facebook_mcp_publisher.youtube_batch_inbox.run_approved_item",self.worker):
            return run_local_inbox(env=self.env|overrides,job_name=self.name,client=self.client)
    def test_disabled_default_or_not_audited(self):
        for k in ["YOUTUBE_BATCH_WORKER_ENABLED","YOUTUBE_PUBLIC_POSTING_AUDITED"]:
            self.assertEqual(self.act(**{k:"false"}),"disabled")
        self.worker.assert_not_called()
    def test_exact_protected_row_required(self):
        self.assertEqual(self.act(),"fixture")
        revoked=self.worker.call_args.kwargs["revoked"]
        self.assertFalse(revoked("lot"));self.assertTrue(revoked("other"))
        with sqlite3.connect(self.root/"approval.sqlite") as db:db.execute("UPDATE approval_decisions SET state='revoked'")
        self.assertTrue(revoked("lot"))
    def test_issuer_cannot_reuse_manual_key(self):
        self.assertEqual(self.act(YOUTUBE_BATCH_ISSUER_PUBLIC_KEY_FILE=self.env["YOUTUBE_OWNER_APPROVAL_PUBLIC_KEY_FILE"]),"denied")
        self.worker.assert_not_called()
    def test_bad_path_and_symlink(self):
        self.file.rename(self.root/"outside.json");self.file.symlink_to(self.root/"outside.json")
        self.assertEqual(self.act(),"denied")
        self.worker.assert_not_called()
    def test_release_does_not_match(self):
        self.assertEqual(self.act(YOUTUBE_APPROVED_RELEASE_SHA="b"*40),"denied")
        self.worker.assert_not_called()
