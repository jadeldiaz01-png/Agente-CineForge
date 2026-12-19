from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
try:
    from meta_facebook_mcp_publisher.youtube_batch_issuer import BatchIssuer
    from meta_facebook_mcp_publisher.youtube_batch_approval import validate_receipt
except ModuleNotFoundError:
    from youtube_batch_issuer import BatchIssuer
    from youtube_batch_approval import validate_receipt

class Cases(unittest.TestCase):
    def setUp(self):
        d=TemporaryDirectory();self.addCleanup(d.cleanup)
        self.path=Path(d.name)/"issuer.sqlite";self.key=Ed25519PrivateKey.generate();self.calls=0
        self.a=dict(owner="fixture-owner",issuer="fixture-issuer",channel="fixture-channel",release="a"*40)
        self.ui=BatchIssuer(self.path,**self.a,public_key=self.key.public_key(),sign=self.issue)
        self.manifest=dict(batch="b"*32,not_after=250,items=[dict(id="1"*32,sha256="e"*64,bytes=50,not_before=110,metadata_sha256="f"*64)])
    def issue(self,raw):
        self.calls+=1
        return self.key.sign(raw)
    def view(self,**over):
        return self.ui.view(**(dict(verified_owner=self.a["owner"],manifest=self.manifest,now=100)|over))
    def decide(self,nonce,**over):
        return self.ui.decide(**(dict(verified_owner=self.a["owner"],manifest=self.manifest,now=101,decision="approve",nonce=nonce)|over))
    def test_view_is_not_approval_and_consumer_checks_revocation(self):
        n=self.view()
        self.assertEqual(self.calls,0)
        raw,proof=self.decide(n)
        self.assertEqual(self.calls,1)
        self.assertEqual(validate_receipt(raw,proof,key=self.key.public_key(),**self.a,now=101,is_revoked=self.ui.is_revoked).batch,self.manifest["batch"])
        self.ui.revoke(verified_owner=self.a["owner"],lot=self.manifest["batch"])
        with self.assertRaises(ValueError):validate_receipt(raw,proof,key=self.key.public_key(),**self.a,now=101,is_revoked=self.ui.is_revoked)
    def test_double_click_concurrent(self):
        n=self.view()
        def run(_):
            try:return self.decide(n) is not None
            except ValueError:return False
        with ThreadPoolExecutor(max_workers=8) as a:self.assertEqual(sum(a.map(run,range(8))),1)
        self.assertEqual(self.calls,1)
    def test_reject_does_not_sign_or_allow_a_second_tab(self):
        n1,n2=self.view(),self.view()
        self.assertIsNone(self.decide(n1,decision="reject"))
        with self.assertRaises(ValueError):self.decide(n2)
        self.assertEqual(self.calls,0)
    def test_modified_expired_other_account(self):
        n=self.view();other=deepcopy(self.manifest);other["items"][0]["bytes"]=51
        for opts in (dict(manifest=other),dict(now=251),dict(verified_owner="other")):
            with self.assertRaises(ValueError):self.decide(n,**opts)
        self.assertEqual(self.calls,0)
if __name__=="__main__":unittest.main()
