import unittest
from copy import deepcopy
from unittest.mock import Mock
try:
    from meta_facebook_mcp_publisher.youtube_batch_reconcile import check_recorded_public,Readback
except ModuleNotFoundError:
    from youtube_batch_reconcile import check_recorded_public,Readback
class Cases(unittest.TestCase):
    def setUp(self):
        self.id="fixtureID01";self.api=Mock()
        self.entry={"id":self.id,"snippet":{"channelId":"c"},"status":{"privacyStatus":"public","uploadStatus":"processed"},"processingDetails":{"processingStatus":"succeeded"}}
    def query(self,entries):
        self.api.list.return_value.execute.return_value={"items":entries}
        return check_recorded_public(self.api,recorded_id=self.id,expected_channel="c")
    def test_only_completed_exact(self):
        self.assertEqual(self.query([self.entry]),Readback.CONFIRMED)
        self.assertEqual(self.api.list.call_args.kwargs["id"],self.id)
        self.api.insert.assert_not_called()
    def test_no_id_no_provider_call(self):
        self.assertEqual(check_recorded_public(self.api,recorded_id=None,expected_channel="c"),Readback.HOLD)
        self.api.list.assert_not_called()
        self.api.insert.assert_not_called()
    def test_ambiguity_or_wrong_destination_hold(self):
        for e in ([],[self.entry,self.entry],[dict(self.entry,id="fixtureID02")],[dict(self.entry,snippet={"channelId":"other"})],[dict(self.entry,status={"privacyStatus":"private","uploadStatus":"processed"})]):
            self.assertEqual(self.query(e),Readback.HOLD)
        self.api.insert.assert_not_called()
    def test_still_processing_is_not_confirmation(self):
        e=deepcopy(self.entry);e["processingDetails"]["processingStatus"]="processing"
        self.assertEqual(self.query([e]),Readback.WAIT)
        del e["processingDetails"]
        self.assertEqual(self.query([e]),Readback.WAIT)
    def test_failed_or_auth_error_never_retries(self):
        e=deepcopy(self.entry);e["status"]["uploadStatus"]="failed"
        self.assertEqual(self.query([e]),Readback.HOLD)
        self.api.list.return_value.execute.side_effect=TimeoutError()
        self.assertEqual(check_recorded_public(self.api,recorded_id=self.id,expected_channel="c"),Readback.HOLD)
        self.api.insert.assert_not_called()
if __name__=="__main__":unittest.main()
