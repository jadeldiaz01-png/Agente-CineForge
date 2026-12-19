"""Use actual publisher adapter; fake only the HTTP-equivalent SDK operations."""
import hashlib,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import test_dispatch_fixture as signed_fixtures

exact=Path(__file__).resolve().parents[2]/"src"
if not (exact/"meta_facebook_mcp_publisher/platform_clients.py").is_file():
    exact=Path(__file__).resolve().parent/"exact"
for name,sha in {"platform_clients":"11b8e3fea8851507d38840e238b78d6fbbe387eb","models":"da6eb67e7561382d1357a10832d018ad63e35da9","gates":"caefd2fe28c6f254634b5e758b549b611a05a80f"}.items():
    path=exact/"meta_facebook_mcp_publisher"/(name+".py")
    v=path.read_bytes()
    def blob(data):return hashlib.sha1(b"blob "+str(len(data)).encode()+bytes([0])+data).hexdigest()
    if blob(v)!=sha:raise RuntimeError("Unexpected adapter version")
sys.path.insert(0,str(exact))
from meta_facebook_mcp_publisher.platform_clients import YouTubeClient,_PreparedYouTubeUpload
from meta_facebook_mcp_publisher.models import Platform,PlatformPublishRequest

def simulate_production_adapter(media,metadata,channel,fixture_visibility):
    with tempfile.TemporaryDirectory() as scratch:
        local=Path(scratch)/"not-a-real-video.mp4"
        local.write_bytes(b"transport fixture, not a video")
        return provider_fixture(local,metadata,channel,fixture_visibility)

def provider_fixture(media,metadata,channel,fixture_visibility):
    sdk=Mock()
    videos=sdk.videos.return_value
    videos.insert.return_value.next_chunk.return_value=(None,{"id":"fixture-id"})
    videos.list.return_value.execute.return_value={"items":[{"id":"fixture-id","snippet":{"channelId":channel},"status":{"privacyStatus":fixture_visibility}}]}
    req=PlatformPublishRequest(platform=Platform.YOUTUBE,video_path=media,caption=metadata["description"],idempotency_key="1"*32,
       human_approved=True,video_qc_passed=metadata["qc_passed"],originality_reviewed=metadata["rights_reviewed"],publishing_enabled=True,
       access_token="fixture-only",account_id=channel,public_posting_audited=True,metadata={"title":metadata["title"],"privacy_status":"public"})
    with patch("googleapiclient.http.MediaFileUpload",autospec=True) as media_factory:
        result=YouTubeClient().publish_video(req,prepared=_PreparedYouTubeUpload(channel,"fixture-only",sdk))
    assert media_factory.call_count==1, (result.status,result.error)
    assert videos.insert.call_count==1
    assert videos.list.call_count==1
    return result

class Cases(unittest.TestCase):
    def test_confirmed_public(self):
        r=simulate_production_adapter(Path("/synthetic-does-not-exist.mp4"),
            dict(title="Clip A",description="Dry run",qc_passed=True,rights_reviewed=True),"fixture","public")
        self.assertEqual((r.ok,r.status),(True,"CONFIRMED"))
    def test_private_readback_never_confirmed_as_public(self):
        r=simulate_production_adapter(Path("/synthetic-does-not-exist.mp4"),
            dict(title="Clip B",description="Dry run",qc_passed=True,rights_reviewed=True),"fixture","private")
        self.assertEqual((r.ok,r.status,r.remote_id),(False,"UNKNOWN","fixture-id"))
    def test_readback_uncertain_stops_signed_queue(self):
        lab=signed_fixtures.TestDispatch()
        lab.setUp()
        self.addCleanup(lab.doCleanups)
        r=simulate_production_adapter(None,dict(title="Clip A",description="Dry run",qc_passed=True,rights_reviewed=True),"fixture","private")
        self.assertEqual(lab.send(fixture_result=r.status),"simulated_unknown")
        self.assertEqual(lab.send(1),"paused_for_reconciliation")
        self.assertEqual(lab.count(),1)
if __name__=="__main__":unittest.main()
