import unittest
from unittest import mock

from tvd import tvclient
from tvd.tvclient import SamsungTV, TVUnauthorized, TVUnreachable


class EmptyToken(unittest.TestCase):
    def test_empty_token_raises_and_opens_no_socket(self):
        tv = SamsungTV("192.0.2.1", "")
        with mock.patch.object(tvclient, "_WebSocket") as ws, \
                mock.patch.object(tvclient.socket, "create_connection") as cc:
            with self.assertRaises(TVUnauthorized):
                tv.key("POWER")
        ws.assert_not_called()
        cc.assert_not_called()

    def test_disallowed_key_rejected_before_network(self):
        tv = SamsungTV("192.0.2.1", "fake")
        with mock.patch.object(tvclient, "_WebSocket") as ws:
            with self.assertRaises(ValueError):
                tv.key("FORMAT_DISK")
        ws.assert_not_called()

    def test_refusal_events_raise_unauthorized(self):
        for ev in ("ms.channel.unauthorized", "ms.channel.timeOut"):
            with self.assertRaises(TVUnauthorized):
                tvclient.check_event({"event": ev})
        self.assertTrue(tvclient.check_event({"event": "ms.channel.connect"}))
        self.assertFalse(tvclient.check_event({"event": "other"}))

    def test_unreachable_host_maps_to_tvunreachable(self):
        tv = SamsungTV("192.0.2.1", "fake")
        with mock.patch.object(tvclient._OPENER, "open", side_effect=OSError("no route")):
            with self.assertRaises(TVUnreachable):
                tv.power_state()

    def test_power_state_parses_response(self):
        tv = SamsungTV("192.0.2.1", "fake")
        with mock.patch.object(tv, "_rest", return_value=(200, '{"device": {"PowerState": "standby"}}')):
            self.assertEqual(tv.power_state(), "standby")

    def test_parse_volume(self):
        self.assertEqual(tvclient.parse_volume("<CurrentVolume> 12 </CurrentVolume>"), 12)
        with self.assertRaises(tvclient.TVError):
            tvclient.parse_volume("<x/>")


if __name__ == "__main__":
    unittest.main()
