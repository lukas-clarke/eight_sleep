import asyncio
import unittest
from unittest.mock import AsyncMock, patch, call # Add 'call' for checking multiple calls
from datetime import datetime, timedelta, timezone # Import datetime for away_mode test

# Assuming similar import structure as test_auth.py
from custom_components.eight_sleep.pyEight.eight import EightSleep
from custom_components.eight_sleep.pyEight.user import EightUser
from custom_components.eight_sleep.pyEight.exceptions import RequestError # For URL construction
from custom_components.eight_sleep.pyEight.constants import APP_API_URL, CLIENT_API_URL # For URL construction

class TestEightUser(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        # Mock EightSleep device instance.
        # Tests for EightUser will typically mock calls to self.device.api_request
        self.mock_eight_device = AsyncMock(spec=EightSleep)
        self.mock_eight_device.timezone = "America/New_York" # Needed for convert_string_to_datetime

        # Mock device_data on the EightSleep instance if properties rely on it directly
        self.mock_eight_device.device_data = {}
        self.mock_eight_device.device_id = "fake_device_id_for_user_tests"


        self.user_id = "test_user_123"
        self.user_side = "left"
        self.user = EightUser(self.mock_eight_device, self.user_id, self.user_side)

    async def test_set_heating_level(self):
        # Reset mock for each test
        self.mock_eight_device.api_request = AsyncMock()
        # Mock the get_current_heating_level call made before turning on side if needed
        # For set_heating_level, it calls turn_on_side() first.
        # turn_on_side() also calls api_request.

        # To simplify, we can assume turn_on_side works or mock its specific api_request call.
        # Let's mock the sequence of calls expected from set_heating_level:
        # 1. PUT to .../temperature for turn_on_side {"currentState": {"type": "smart"}}
        # 2. PUT to .../temperature for set_heating_level {"currentLevel": 50}
        # 3. PUT to .../temperature for set_heating_level {"timeBased": {"level": 50, "durationSeconds": 7200}}

        self.mock_eight_device.api_request.return_value = {} # Successful API call returns something

        await self.user.set_heating_level(level=50, duration=7200)

        expected_url = f"{APP_API_URL}v1/users/{self.user_id}/temperature"

        # Check the calls made to api_request
        self.assertEqual(self.mock_eight_device.api_request.call_count, 3)

        calls = self.mock_eight_device.api_request.call_args_list

        # Call 1: turn_on_side
        self.assertEqual(calls[0], call('PUT', expected_url, data={'currentState': {'type': 'smart'}}))

        # Call 2: set_heating_level (currentLevel)
        self.assertEqual(calls[1], call('PUT', expected_url, data={'currentLevel': 50}))

        # Call 3: set_heating_level (timeBased)
        self.assertEqual(calls[2], call('PUT', expected_url, data={'timeBased': {'level': 50, 'durationSeconds': 7200}}))

    async def test_set_heating_level_without_powering_on(self):
        self.mock_eight_device.api_request = AsyncMock(return_value={})

        await self.user.set_heating_level(level=50, duration=7200, power_on=False)

        expected_url = f"{APP_API_URL}v1/users/{self.user_id}/temperature"
        self.assertEqual(self.mock_eight_device.api_request.call_count, 2)

        calls = self.mock_eight_device.api_request.call_args_list
        self.assertEqual(calls[0], call('PUT', expected_url, data={'currentLevel': 50}))
        self.assertEqual(calls[1], call('PUT', expected_url, data={'timeBased': {'level': 50, 'durationSeconds': 7200}}))

    async def test_set_heating_level_without_duration_sends_only_the_level(self):
        # Without a duration the level is not wrapped in a time-based override
        # that expires and hands control back to the schedule.
        self.mock_eight_device.api_request = AsyncMock(return_value={})

        await self.user.set_heating_level(level=50, power_on=False)

        expected_url = f"{APP_API_URL}v1/users/{self.user_id}/temperature"
        self.assertEqual(
            self.mock_eight_device.api_request.call_args_list,
            [call('PUT', expected_url, data={'currentLevel': 50})],
        )

    async def test_set_heating_level_clamps_what_is_sent(self):
        # The clamp used to run after the request bodies were built.
        expected_url = f"{APP_API_URL}v1/users/{self.user_id}/temperature"
        for level, sent in ((250, 100), (-250, -100)):
            with self.subTest(level=level):
                self.mock_eight_device.api_request = AsyncMock(return_value={})

                await self.user.set_heating_level(level=level, duration=60, power_on=False)

                self.assertEqual(
                    self.mock_eight_device.api_request.call_args_list,
                    [
                        call('PUT', expected_url, data={'currentLevel': sent}),
                        call('PUT', expected_url, data={'timeBased': {'level': sent, 'durationSeconds': 60}}),
                    ],
                )

    async def test_set_smart_heating_level_updates_cached_schedule(self):
        expected_url = f"{APP_API_URL}v1/users/{self.user_id}/temperature"
        self.mock_eight_device.api_request = AsyncMock(side_effect=[
            {"smart": {"bedTimeLevel": -20, "initialSleepLevel": 20, "finalSleepLevel": 20}},  # GET
            {},  # PUT
        ])

        await self.user.set_smart_heating_level(30, "initialSleepLevel")

        expected = {"bedTimeLevel": -20, "initialSleepLevel": 30, "finalSleepLevel": 20}
        self.assertEqual(
            self.mock_eight_device.api_request.call_args_list[1],
            call('PUT', expected_url, data={"smart": expected}),
        )
        # The cached schedule (exposed as sensor attributes) reflects the change immediately
        self.assertEqual(self.user.smart_schedule, expected)

    @patch('custom_components.eight_sleep.pyEight.user.datetime') # Mock datetime within user.py
    async def test_set_away_mode_start(self, mock_datetime):
        self.mock_eight_device.api_request = AsyncMock(return_value={})

        # Mock datetime.utcnow() to return a fixed time for predictable payload
        fixed_utcnow = datetime(2023, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        mock_datetime.utcnow.return_value = fixed_utcnow

        # The method calculates 'now' as 24 hours ago
        expected_api_timestamp = (fixed_utcnow - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

        await self.user.set_away_mode("start")

        expected_url = f"{APP_API_URL}v1/users/{self.user_id}/away-mode"
        expected_payload = {"awayPeriod": {"start": expected_api_timestamp}}

        # set_away_mode must first re-sync this user's current-device/bed side so the
        # away-mode call is scoped to the correct pod on multi-pod accounts (GH #116),
        # then issue the away-mode call itself.
        expected_bed_side_url = f"{CLIENT_API_URL}/users/{self.user_id}/current-device"
        expected_bed_side_payload = {"id": str(self.mock_eight_device.device_id), "side": self.user_side}

        self.assertEqual(self.mock_eight_device.api_request.call_count, 2)
        calls = self.mock_eight_device.api_request.call_args_list
        self.assertEqual(
            calls[0], call('PUT', expected_bed_side_url, data=expected_bed_side_payload, return_json=False)
        )
        self.assertEqual(calls[1], call('PUT', expected_url, data=expected_payload))

    @patch('custom_components.eight_sleep.pyEight.user.datetime')
    async def test_set_away_mode_skips_bed_side_sync_when_side_unknown(self, mock_datetime):
        """If we never learned this user's side, don't send an invalid current-device call."""
        self.mock_eight_device.api_request = AsyncMock(return_value={})
        self.user.side = None

        fixed_utcnow = datetime(2023, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        mock_datetime.utcnow.return_value = fixed_utcnow
        expected_api_timestamp = (fixed_utcnow - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

        await self.user.set_away_mode("start")

        expected_url = f"{APP_API_URL}v1/users/{self.user_id}/away-mode"
        expected_payload = {"awayPeriod": {"start": expected_api_timestamp}}

        # Only the away-mode call should have been made; no current-device call.
        self.mock_eight_device.api_request.assert_called_once_with(
            'PUT', expected_url, data=expected_payload
        )

    @patch('custom_components.eight_sleep.pyEight.user.datetime')
    async def test_set_away_mode_still_proceeds_if_bed_side_sync_fails(self, mock_datetime):
        """A failure syncing current-device shouldn't block the away-mode call itself."""
        fixed_utcnow = datetime(2023, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        mock_datetime.utcnow.return_value = fixed_utcnow
        expected_api_timestamp = (fixed_utcnow - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

        expected_bed_side_url = f"{CLIENT_API_URL}/users/{self.user_id}/current-device"
        expected_away_url = f"{APP_API_URL}v1/users/{self.user_id}/away-mode"

        async def api_request_side_effect(method, url, **kwargs):
            if url == expected_bed_side_url:
                raise Exception("boom")
            return {}

        self.mock_eight_device.api_request = AsyncMock(side_effect=api_request_side_effect)

        await self.user.set_away_mode("start")

        expected_payload = {"awayPeriod": {"start": expected_api_timestamp}}
        calls = self.mock_eight_device.api_request.call_args_list
        self.assertEqual(self.mock_eight_device.api_request.call_count, 2)
        self.assertEqual(calls[1], call('PUT', expected_away_url, data=expected_payload))

    async def test_current_hrv_property_with_data(self):
        # Mock the user's trends data
        self.user.trends = [
            { # Trend 0 (current)
                "sessions": [{
                    "timeseries": { "heartRate": [["ts", 60]] }, # Minimal timeseries
                }],
                "sleepQualityScore": {
                    "hrv": {"current": 55.0}
                }
            }
        ]
        self.assertEqual(self.user.current_hrv, 55.0)

    async def test_current_hrv_property_no_data(self):
        self.user.trends = [] # No trend data
        self.assertIsNone(self.user.current_hrv)

    async def test_current_hrv_property_missing_keys(self):
        self.user.trends = [
            {
                "sessions": [{}],
                "sleepQualityScore": {} # Missing hrv or current
            }
        ]
        self.assertIsNone(self.user.current_hrv)

    async def test_current_hrv_property_string_none(self):
        # Test the fix for string "None"
        self.user.trends = [
            {
                "sessions": [{}],
                "sleepQualityScore": {
                    "hrv": {"current": "None"}
                }
            }
        ]
        self.assertIsNone(self.user.current_hrv)

    async def test_corrected_side_for_key(self):
        self.assertEqual(self.user.corrected_side_for_key, "left")

        self.user.side = "right"
        self.assertEqual(self.user.corrected_side_for_key, "right")

        self.user.side = "solo"
        self.assertEqual(self.user.corrected_side_for_key, "left")

        with patch('custom_components.eight_sleep.pyEight.user._LOGGER') as mock_logger:
            self.user.side = None
            self.assertEqual(self.user.corrected_side_for_key, "left")
            mock_logger.warning.assert_called_once()


def _pillow_resp():
    """Fresh copy per test: these dicts get mutated in place."""
    return {
        "devices": [
            {
                "device": {"deviceId": "pod_1", "side": "left", "specialization": "pod"},
                "currentLevel": -25,
                "currentState": {"type": "smart:bedtime"},
                "smart": {"bedTimeLevel": 95, "initialSleepLevel": -3, "finalSleepLevel": 7},
            },
            {
                "device": {"deviceId": "pillow_1", "side": "left", "specialization": "pillow"},
                "currentLevel": 10,
                "currentDeviceLevel": -28,
                "overrideLevels": {},
                "currentState": {"type": "smart:bedtime"},
                "smart": {"bedTimeLevel": 17, "initialSleepLevel": -35, "finalSleepLevel": -19},
            }
        ],
        "temperatureSettings": [{"name": "pillow", "bedTimeLevel": 17}],
    }


class TestEightUserPillow(unittest.IsolatedAsyncioTestCase):
    """Pillow support via /temperature/{pod|pillow|all} (#138)."""
class TestEightUserBase(unittest.IsolatedAsyncioTestCase):
    """Tests for bed base control when base data is missing or partial (#144)."""

    def setUp(self):
        self.mock_eight_device = AsyncMock(spec=EightSleep)
        self.mock_eight_device.timezone = "America/New_York"
        self.mock_eight_device.device_data = {}
        self.mock_eight_device.device_id = "pod_1"
        self.user = EightUser(self.mock_eight_device, "test_user_123", "left")

    async def test_no_pillow_before_any_fetch(self):
        self.assertFalse(self.user.has_pillow)
        self.assertIsNone(self.user.pillow_level)
        self.assertFalse(self.user.pillow_is_on)

    async def test_update_pillow_data_populates_state(self):
        self.mock_eight_device.api_request = AsyncMock(return_value=_pillow_resp())

        await self.user.update_pillow_data()

        self.assertTrue(self.user.has_pillow)
        self.assertEqual(self.user.pillow_level, 10)
        self.assertEqual(self.user.pillow_state, "smart:bedtime")
        self.assertTrue(self.user.pillow_is_on)
        url = self.mock_eight_device.api_request.await_args[0][1]
        self.assertTrue(url.endswith("/temperature/all"))

    async def test_bed_without_pillow_reports_none(self):
        """An empty devices list must leave has_pillow False, not raise."""
        self.mock_eight_device.api_request = AsyncMock(return_value={"devices": []})

        await self.user.update_pillow_data()

        self.assertFalse(self.user.has_pillow)
        self.assertIsNone(self.user.pillow_level)

    async def test_pillow_fetch_failure_does_not_propagate(self):
        """A failed pillow lookup must not abort the whole user update."""
        self.mock_eight_device.api_request = AsyncMock(side_effect=RequestError("boom"))

        await self.user.update_pillow_data()

        self.assertFalse(self.user.has_pillow)

    async def test_pillow_off_reports_not_on(self):
        resp = {"devices": [{"device": {"deviceId": "pod_1", "specialization": "pod"}, "currentLevel": 0,
                             "currentState": {"type": "off"}},
                            {"device": {"specialization": "pillow"}, "currentLevel": 0,
                             "currentState": {"type": "off"}}]}
        self.mock_eight_device.api_request = AsyncMock(return_value=resp)

        await self.user.update_pillow_data()

        self.assertTrue(self.user.has_pillow)
        self.assertFalse(self.user.pillow_is_on)

    async def test_set_level_powers_on_first_when_off(self):
        """Writing a level to an off pillow is a silent no-op at the API."""
        self.mock_eight_device.api_request = AsyncMock(return_value=_pillow_resp())
        await self.user.update_pillow_data()
        # devices[0] es el pod; apagar la ALMOHADA, no el pod.
        almohada = next(d for d in self.user._pillow_data["devices"]
                        if d["device"].get("specialization") == "pillow")
        almohada["currentState"] = {"type": "off"}
        self.mock_eight_device.api_request = AsyncMock()

        await self.user.set_pillow_level(20)

        cuerpos = [c.kwargs.get("data") for c in self.mock_eight_device.api_request.await_args_list]
        self.assertEqual(cuerpos[0], {"currentState": {"type": "smart"}})
        self.assertEqual(cuerpos[1], {"currentLevel": 20})

    async def test_set_level_skips_power_on_when_already_on(self):
        self.mock_eight_device.api_request = AsyncMock(return_value=_pillow_resp())
        await self.user.update_pillow_data()
        self.mock_eight_device.api_request = AsyncMock()

        await self.user.set_pillow_level(20)

        self.assertEqual(self.mock_eight_device.api_request.await_count, 1)

    async def test_set_level_clamps_to_api_range(self):
        self.mock_eight_device.api_request = AsyncMock()

        await self.user.set_pillow_level(500, power_on=False)
        await self.user.set_pillow_level(-500, power_on=False)

        cuerpos = [c.kwargs.get("data") for c in self.mock_eight_device.api_request.await_args_list]
        self.assertEqual(cuerpos[0], {"currentLevel": 100})
        self.assertEqual(cuerpos[1], {"currentLevel": -100})


    async def test_shared_bed_picks_the_users_own_pillow(self):
        """A bed with a pillow per side must not resolve to devices[0]."""
        resp = {
            "devices": [
                {"device": {"deviceId": "pod_1", "side": "left", "specialization": "pod"},
                 "currentLevel": 0, "currentState": {"type": "off"}},
                {"device": {"deviceId": "p_right", "side": "right", "specialization": "pillow"},
                 "currentLevel": 80, "currentState": {"type": "smart:bedtime"}},
                {"device": {"deviceId": "p_left", "side": "left", "specialization": "pillow"},
                 "currentLevel": 10, "currentState": {"type": "off"}},
            ]
        }
        self.mock_eight_device.api_request = AsyncMock(return_value=resp)

        await self.user.update_pillow_data()   # user side is "left"

        self.assertEqual(self.user.pillow_device["device"]["deviceId"], "p_left")
        self.assertEqual(self.user.pillow_level, 10)
        self.assertFalse(self.user.pillow_is_on)

    async def test_solo_side_maps_to_left(self):
        """A solo bed reports side 'solo' but the payload says 'left'."""
        self.user.side = "solo"
        resp = {"devices": [{"device": {"deviceId": "pod_1", "specialization": "pod"}, "currentLevel": 0,
                             "currentState": {"type": "off"}},
                            {"device": {"side": "left", "specialization": "pillow"}, "currentLevel": 5,
                             "currentState": {"type": "smart:bedtime"}}]}
        self.mock_eight_device.api_request = AsyncMock(return_value=resp)

        await self.user.update_pillow_data()

        self.assertTrue(self.user.has_pillow)
        self.assertEqual(self.user.pillow_level, 5)

    async def test_explicit_solo_pillow(self):
        """A solo pillow must still belong to the configured Pod and user."""
        self.user.side = "solo"
        resp = _pillow_resp()
        for entry in resp["devices"]:
            entry["device"]["side"] = "solo"
        self.mock_eight_device.api_request = AsyncMock(return_value=resp)

        await self.user.update_pillow_data()

        self.assertTrue(self.user.has_pillow)
        self.assertEqual(self.user.pillow_level, 10)
        self.assertEqual(self.user.pillow_state, "smart:bedtime")
        for side in ("left", "right", None):
            with self.subTest(side=side):
                self.user.side = side
                self.assertFalse(self.user.has_pillow)
        self.user.side = "solo"
        self.mock_eight_device.device_id = "different_pod"
        self.assertFalse(self.user.has_pillow)

    async def test_solo_pillow_does_not_override_existing_match(self):
        """Keep the left match even when a solo entry appears first."""
        self.user.side = "solo"
        resp = _pillow_resp()
        resp["devices"].insert(0, {
            "device": {"side": "solo", "specialization": "pillow"},
            "currentLevel": 40,
        })
        self.mock_eight_device.api_request = AsyncMock(return_value=resp)

        await self.user.update_pillow_data()

        self.assertEqual(self.user.pillow_level, 10)

    async def test_pillow_on_the_other_side_only_is_not_mine(self):
        """A partner's pillow must not be surfaced as this user's."""
        resp = {"devices": [{"device": {"deviceId": "pod_1", "specialization": "pod"}, "currentLevel": 0,
                             "currentState": {"type": "off"}},
                            {"device": {"side": "right", "specialization": "pillow"}, "currentLevel": 40,
                             "currentState": {"type": "smart:bedtime"}}]}
        self.mock_eight_device.api_request = AsyncMock(return_value=resp)

        await self.user.update_pillow_data()   # user side is "left"

        self.assertFalse(self.user.has_pillow)
        self.assertIsNone(self.user.pillow_level)

    async def test_payload_without_side_still_resolves(self):
        """Defensive: a single entry with no side info still counts as mine."""
        resp = {"devices": [{"device": {"deviceId": "pod_1", "specialization": "pod"}, "currentLevel": 0,
                             "currentState": {"type": "off"}},
                            {"device": {"specialization": "pillow"}, "currentLevel": 7,
                             "currentState": {"type": "smart:bedtime"}}]}
        self.mock_eight_device.api_request = AsyncMock(return_value=resp)

        await self.user.update_pillow_data()

        self.assertTrue(self.user.has_pillow)
        self.assertEqual(self.user.pillow_level, 7)


    async def test_pillow_from_another_bed_is_not_created_here(self):
        """The owner is a user on every pod they administer (#146 soak).

        The route is user-scoped, so a Pod 4 entry receives the Pod 5's pillow.
        Only the bed whose pod is in the payload may claim it.
        """
        resp = {
            "devices": [
                {"device": {"deviceId": "pod_5", "side": "left", "specialization": "pod"},
                 "currentLevel": 0, "currentState": {"type": "off"}},
                {"device": {"deviceId": "pillow_1", "side": "left", "specialization": "pillow"},
                 "currentLevel": 10, "currentState": {"type": "smart:bedtime"}},
            ]
        }
        self.mock_eight_device.device_id = "pod_4"   # this entry is the other bed
        self.mock_eight_device.api_request = AsyncMock(return_value=resp)

        await self.user.update_pillow_data()

        self.assertFalse(self.user.has_pillow)

    async def test_pillow_claimed_by_the_bed_that_owns_it(self):
        """The same payload, asked from the Pod 5 entry, does create it."""
        resp = {
            "devices": [
                {"device": {"deviceId": "pod_5", "side": "left", "specialization": "pod"},
                 "currentLevel": 0, "currentState": {"type": "off"}},
                {"device": {"deviceId": "pillow_1", "side": "left", "specialization": "pillow"},
                 "currentLevel": 10, "currentState": {"type": "smart:bedtime"}},
            ]
        }
        self.mock_eight_device.device_id = "pod_5"
        self.mock_eight_device.api_request = AsyncMock(return_value=resp)

        await self.user.update_pillow_data()

        self.assertTrue(self.user.has_pillow)
        self.assertEqual(self.user.pillow_level, 10)

    async def test_pod_entry_is_never_mistaken_for_the_pillow(self):
        """`/temperature/all` returns the pod on the same side; filter by type."""
        resp = {"devices": [
            {"device": {"deviceId": "pod_1", "side": "left", "specialization": "pod"},
             "currentLevel": -25, "currentState": {"type": "smart:bedtime"}}
        ]}
        self.mock_eight_device.api_request = AsyncMock(return_value=resp)

        await self.user.update_pillow_data()

        self.assertFalse(self.user.has_pillow)
        self.assertIsNone(self.user.pillow_level)

    async def test_turn_on_and_off_use_the_pillow_route(self):
        self.mock_eight_device.api_request = AsyncMock()

        await self.user.turn_on_pillow()
        await self.user.turn_off_pillow()

        for call_args in self.mock_eight_device.api_request.await_args_list:
            self.assertTrue(call_args[0][1].endswith("/temperature/pillow"))
        self.mock_eight_device.device_id = "fake_device_id"
        self.mock_eight_device.has_base = True
        self.user = EightUser(self.mock_eight_device, "test_user_123", "left")
        self.user._base_data = {}

    async def test_set_base_angle_without_base_data_still_sends_request(self):
        """An empty _base_data must not stop the command from reaching the API.

        `update_base_data` swallows a failed GET /base (the API answers 404
        BaseOffline when the frame is unplugged), leaving _base_data empty. The
        optimistic local write then raised KeyError *before* the POST, so the
        user's request was silently dropped.
        """
        self.mock_eight_device.api_request = AsyncMock()

        await self.user.set_base_angle(leg_angle=10, torso_angle=20)

        self.mock_eight_device.api_request.assert_awaited_once()
        args, kwargs = self.mock_eight_device.api_request.await_args
        self.assertEqual(args[0], "POST")
        self.assertEqual(kwargs["data"]["legAngle"], 10)
        self.assertEqual(kwargs["data"]["torsoAngle"], 20)

    async def test_set_base_angle_with_partial_base_data(self):
        """Only one of the two angle keys present must not raise either."""
        self.user._base_data = {"left": {"leg": {"currentAngle": 0}}}
        self.mock_eight_device.api_request = AsyncMock()

        await self.user.set_base_angle(leg_angle=5, torso_angle=15)

        self.mock_eight_device.api_request.assert_awaited_once()

    async def test_set_base_angle_updates_local_state_when_present(self):
        """The optimistic local update must still happen when the keys exist."""
        self.user._base_data = {
            "left": {"leg": {"currentAngle": 0}, "torso": {"currentAngle": 0}}
        }
        self.mock_eight_device.api_request = AsyncMock()

        await self.user.set_base_angle(leg_angle=7, torso_angle=12)

        self.assertEqual(self.user.leg_angle, 7)
        self.assertEqual(self.user.torso_angle, 12)

    async def test_set_base_preset_without_base_data_still_sends_request(self):
        """set_base_preset must survive empty base data the same way."""
        self.mock_eight_device.api_request = AsyncMock()

        await self.user.set_base_preset("sleep")

        self.mock_eight_device.api_request.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
