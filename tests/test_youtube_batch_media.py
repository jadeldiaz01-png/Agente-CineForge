from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
try:
    from meta_facebook_mcp_publisher.youtube_batch_approval import canonical,Item,VerifiedBatch
    from meta_facebook_mcp_publisher.youtube_batch_media import stage_verified_item
except ModuleNotFoundError:
    from youtube_batch_approval import canonical,Item,VerifiedBatch
    from youtube_batch_media import stage_verified_item

class Cases(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name).resolve()
        self.f=self.root/"test.mp4"
        self.f.write_bytes(b"abc")
        self.meta=dict(privacy_status="public",title="test",video_qc_passed=True,originality_reviewed=True)
        i=Item("1"*32,sha256(b"abc").hexdigest(),3,100,sha256(canonical(self.meta)).hexdigest())
        self.args=dict(verified=VerifiedBatch("2"*32,"issuer","channel","a"*40,200,(i,)),item_id=i.id,root=self.root,name=self.f.name,metadata=self.meta,now=120)
    def test_sealed_copy_remains_exact_after_source_replaced(self):
        with stage_verified_item(**self.args) as s:
            self.f.write_bytes(b"xyz");self.meta["title"]="mutated"
            self.assertEqual(s.path.read_bytes(),b"abc")
            self.assertIn(b'"title":"test"',s.metadata_bytes)
            self.assertEqual(s.path.stat().st_mode&0o777,0o400)
        self.assertFalse(s.path.exists())
    def test_bad_file_same_size_rejected(self):
        self.f.write_bytes(b"xyz")
        with self.assertRaises(ValueError),stage_verified_item(**self.args):pass
    def test_no_paths_or_symlinks_or_special_files(self):
        (self.root/"link.mp4").symlink_to(self.f);os.mkfifo(self.root/"pipe.mp4")
        for name in ("../test.mp4","link.mp4","pipe.mp4"):
            with self.subTest(name=name), self.assertRaises((ValueError,OSError)),stage_verified_item(**(self.args|{"name":name})):pass
    def test_other_item_metadata_or_expiry(self):
        for change in (dict(item_id="3"*32),dict(metadata=dict(self.meta,title="changed")),dict(now=200),dict(now=99)):
            with self.subTest(change=change),self.assertRaises(ValueError),stage_verified_item(**(self.args|change)):pass
if __name__=="__main__":unittest.main()
