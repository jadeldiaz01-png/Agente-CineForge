from copy import deepcopy
from hashlib import sha256
import unittest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
try:
    from meta_facebook_mcp_publisher.youtube_batch_approval import ACTION,canonical,matches_item,validate_receipt
except ModuleNotFoundError:
    from youtube_batch_approval import ACTION,canonical,matches_item,validate_receipt

class Tests(unittest.TestCase):
    def setUp(self):
        self.k=Ed25519PrivateKey.generate()
        self.meta=dict(title="fixture",privacy_status="public",originality_reviewed=True,video_qc_passed=True)
        self.item=dict(id="b"*32,sha256="c"*64,bytes=12,not_before=110,metadata_sha256=sha256(canonical(self.meta)).hexdigest())
        self.p=dict(action=ACTION,issuer="fixture-issuer",owner="fixture-owner",channel="fixture-channel",release="a"*40,batch="d"*32,iat=100,exp=250,items=[self.item])
        self.args=dict(key=self.k.public_key(),issuer=self.p["issuer"],owner=self.p["owner"],channel=self.p["channel"],release=self.p["release"],now=120,is_revoked=lambda _:False)
    def verify(self, payload=None, **opts):
        raw=canonical(payload or self.p);sig=self.k.sign(raw)
        return validate_receipt(raw,sig,**(self.args|opts))
    def test_exact_bound_to_metadata(self):
        b=self.verify()
        args=dict(file_sha256="c"*64,file_bytes=12,metadata=self.meta,now=120,expires=b.expires)
        self.assertTrue(matches_item(b.items[0],**args))
        for change in [dict(metadata=dict(self.meta,title="changed")),dict(file_bytes=11),dict(file_sha256="e"*64),dict(now=250),dict(now=109),dict(metadata=dict(self.meta,privacy_status="private"))]:
            self.assertFalse(matches_item(b.items[0],**(args|change)))
    def test_only_pinned_context(self):
        for change in [dict(key=Ed25519PrivateKey.generate().public_key()),dict(issuer="other"),dict(owner="other"),dict(channel="other"),dict(release="c"*40),dict(now=250),dict(is_revoked=lambda _:True),dict(is_revoked=lambda _:None)]:
            with self.assertRaises(ValueError):self.verify(**change)
        def denied(_):raise OSError("unavailable")
        with self.assertRaises(ValueError):self.verify(is_revoked=denied)
    def test_other_purpose_and_count(self):
        for p in [dict(self.p,action="youtube.public_upload"),dict(self.p,action="cineforge.staging.dry_run"),dict(self.p,items=[self.item]*3),dict(self.p,items=[self.item]*2),dict(self.p,exp=9999)]:
            with self.assertRaises(ValueError):self.verify(p)
    def test_allow_two_valid_unique_ordered_items(self):
        p=deepcopy(self.p);p["items"].append(dict(self.item,id="c"*32,not_before=120))
        self.assertEqual(len(self.verify(p).items),2)
        p["items"][1]["not_before"]=105
        with self.assertRaises(ValueError):self.verify(p)
    def test_signed_but_noncanonical_denied(self):
        text=canonical(self.p)+b" "
        with self.assertRaises(ValueError):validate_receipt(text,self.k.sign(text),**self.args)
if __name__=="__main__":unittest.main()
