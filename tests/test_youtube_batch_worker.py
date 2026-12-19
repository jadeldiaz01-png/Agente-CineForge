from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from meta_facebook_mcp_publisher.youtube_batch_approval import ACTION,canonical
from meta_facebook_mcp_publisher.youtube_batch_worker import WorkerConfig,run_approved_item

class Cases(TestCase):
    def setUp(self):
        d=TemporaryDirectory();self.addCleanup(d.cleanup)
        self.root=Path(d.name).resolve();self.file=self.root/"clip.mp4";self.file.write_bytes(b"fixture")
        self.key=Ed25519PrivateKey.generate()
        self.cfg=WorkerConfig(self.key.public_key(),"issuer","owner","chan","a"*40,self.root,enabled=True,audited_public=True)
        self.meta=dict(title="Clip",description="fixture",category_id="20",tags=["test"],made_for_kids=False,privacy_status="public",video_qc_passed=True,originality_reviewed=True)
        self.item="c"*32
        doc=dict(action=ACTION,issuer="issuer",owner="owner",channel="chan",release="a"*40,batch="b"*32,iat=100,exp=220,
                 items=[dict(id=self.item,sha256=sha256(b"fixture").hexdigest(),bytes=7,metadata_sha256=sha256(canonical(self.meta)).hexdigest(),not_before=110)])
        self.raw=canonical(doc)
        self.client=Mock()
        self.video_service=Mock()
        self.video_service.videos.return_value.list.return_value.execute.return_value={"items":[
            {"id":"fixtureID01","snippet":{"channelId":"chan"},"status":{"privacyStatus":"public","uploadStatus":"processed"},
             "processingDetails":{"processingStatus":"succeeded"}}]}
        self.client.prepare_upload.return_value=SimpleNamespace(channel_id="chan",access_token="fixture",service=self.video_service)
        self.client.publish_video.return_value=SimpleNamespace(ok=True,status="CONFIRMED",remote_id="fixtureID01")
        self.ledger=Mock();self.ledger.reserve.return_value="reserved"
    def send(self,**overrides):
        return run_approved_item(**(dict(config=self.cfg,receipt=self.raw,proof=self.key.sign(self.raw),item_id=self.item,name="clip.mp4",
               metadata=self.meta,client=self.client,reservation=self.ledger,revoked=lambda _:False,clock=lambda:120)|overrides))
    def test_default_off_and_unaudited(self):
        for key in ["enabled","audited_public"]:
            self.assertEqual(self.send(config=replace(self.cfg,**{key:False})),"disabled")
        self.client.prepare_upload.assert_not_called()
        self.ledger.reserve.assert_not_called()
    def test_exact_sends_once(self):
        self.assertEqual(self.send(),"confirmed")
        self.client.publish_video.assert_called_once()
        self.ledger.finish.assert_called_once_with(self.item,"CONFIRMED","fixtureID01")
    def test_bad_proof_or_changed_bytes_no_reserve(self):
        self.assertEqual(self.send(proof=b"x"*64),"denied")
        self.file.write_bytes(b"changed")
        self.assertEqual(self.send(),"denied")
        self.ledger.reserve.assert_not_called()
        self.client.publish_video.assert_not_called()
    def test_revocation_race_before_send(self):
        flag=[False,False,True]
        self.assertEqual(self.send(revoked=lambda _:flag.pop(0)),"canceled")
        self.client.publish_video.assert_not_called()
        self.ledger.finish.assert_called_once_with(self.item,"CANCELED_BEFORE_SEND",None)
    def test_unknown_and_failed_finish_no_resend(self):
        self.client.publish_video.side_effect=TimeoutError()
        self.assertEqual(self.send(),"unknown")
        self.client.publish_video.assert_called_once()
        self.ledger.finish.assert_called_with(self.item,"UNKNOWN",None)
        self.ledger.reserve.return_value="paused_for_reconciliation"
        self.assertEqual(self.send(),"paused_for_reconciliation")
        self.client.publish_video.assert_called_once()
    def test_processing_receipt_keeps_id_but_does_not_release(self):
        x=self.video_service.videos.return_value.list.return_value.execute.return_value["items"][0]
        x["processingDetails"]["processingStatus"]="processing"
        self.assertEqual(self.send(),"unknown")
        self.ledger.finish.assert_called_with(self.item,"UNKNOWN","fixtureID01")
