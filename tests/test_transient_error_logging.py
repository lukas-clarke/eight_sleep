import logging
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.eight_sleep.pyEight.constants import APP_API_URL
from custom_components.eight_sleep.pyEight.eight import EightSleep
from custom_components.eight_sleep.pyEight.exceptions import RequestError
from custom_components.eight_sleep.pyEight.user import EightUser

LOGGER = "custom_components.eight_sleep.pyEight.eight"
USER_LOGGER = "custom_components.eight_sleep.pyEight.user"
BASE_URL = APP_API_URL + "v1/users/user/base"
PLAYER_URL = APP_API_URL + "v1/users/user/audio/player"

PROX_TRIGGER = (
    409,
    {
        "message": "Movement Sensor Triggered on Frame, please return to flat to process further commands",
        "errorType": "ProxTrigger",
    },
)
POD_OFFLINE = (404, {"message": "Device Not Found", "errorType": "PodOffline"})
OK = (200, {"result": "ok"})


def response(status, details):
    return SimpleNamespace(status=status, json=AsyncMock(return_value=details))


@pytest.fixture
def eight():
    session = MagicMock(request=AsyncMock())
    with patch("custom_components.eight_sleep.pyEight.eight.atexit.register"):
        eight = EightSleep("user", "password", "UTC", client_session=session)
    eight._token = SimpleNamespace(bearer_token="token", expiration=time.time() + 3600)
    return eight


async def poll(eight, url, results):
    eight._api_session.request.side_effect = [response(*r) for r in results]
    for _ in results:
        try:
            await eight.api_request("get", url)
        except RequestError:
            pass


def levels(caplog, logger=LOGGER):
    return [record.levelno for record in caplog.records if record.name == logger]


@pytest.mark.asyncio
async def test_transient_condition_warns_once_then_debug_then_recovers(eight, caplog):
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        await poll(eight, BASE_URL, [PROX_TRIGGER] * 3 + [OK])
    assert levels(caplog) == [
        logging.WARNING,
        logging.DEBUG,
        logging.DEBUG,
        logging.INFO,
    ]


@pytest.mark.asyncio
async def test_new_episode_warns_again(eight, caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        await poll(eight, BASE_URL, [PROX_TRIGGER, OK, PROX_TRIGGER])
    assert levels(caplog) == [logging.WARNING, logging.WARNING]


@pytest.mark.asyncio
async def test_change_of_condition_warns(eight, caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        await poll(eight, BASE_URL, [PROX_TRIGGER, POD_OFFLINE, POD_OFFLINE])
    assert levels(caplog) == [logging.WARNING, logging.WARNING]


@pytest.mark.asyncio
async def test_each_url_warns_on_its_own(eight, caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        await poll(eight, BASE_URL, [POD_OFFLINE])
        await poll(eight, PLAYER_URL, [POD_OFFLINE])
    assert levels(caplog) == [logging.WARNING, logging.WARNING]


@pytest.mark.asyncio
async def test_transient_error_keeps_status_and_details(eight):
    eight._api_session.request.side_effect = [response(*POD_OFFLINE)]
    with pytest.raises(RequestError) as raised:
        await eight.api_request("get", BASE_URL)
    assert raised.value.status == 404
    assert raised.value.error_type == "PodOffline"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,details",
    [
        (404, {"message": "Device Not Found"}),
        (404, {"message": "Device Not Found", "errorType": "SomethingElse"}),
        (500, "PodOffline"),
    ],
)
async def test_other_failures_remain_errors(eight, caplog, status, details):
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        await poll(eight, BASE_URL, [(status, details)] * 2)
    assert levels(caplog) == [logging.ERROR, logging.ERROR]


@pytest.mark.asyncio
@pytest.mark.parametrize("status,details", [PROX_TRIGGER, POD_OFFLINE])
async def test_base_update_keeps_last_data_without_warning(eight, caplog, status, details):
    user = EightUser(eight, "user", "left")
    eight._has_base = True
    user._base_data = {"left": {"leg": {"currentAngle": 10}}}
    eight._api_session.request.side_effect = [response(status, details)]

    with caplog.at_level(logging.DEBUG, logger=USER_LOGGER):
        await user.update_base_data()

    assert user._base_data == {"left": {"leg": {"currentAngle": 10}}}
    assert levels(caplog, USER_LOGGER) == [logging.DEBUG]


@pytest.mark.asyncio
async def test_base_update_still_warns_on_other_failures(eight, caplog):
    user = EightUser(eight, "user", "left")
    eight._has_base = True
    eight._api_session.request.side_effect = [response(404, {"message": "Not Found"})]

    with caplog.at_level(logging.DEBUG, logger=USER_LOGGER):
        await user.update_base_data()

    assert levels(caplog, USER_LOGGER) == [logging.WARNING]


@pytest.mark.asyncio
async def test_player_state_pod_offline_is_debug(eight, caplog):
    user = EightUser(eight, "user", "left")
    user._player_state = {"state": "Playing"}
    eight._api_session.request.side_effect = [response(*POD_OFFLINE)]

    with caplog.at_level(logging.DEBUG, logger=USER_LOGGER):
        await user.update_player_state()

    assert user._player_state is None
    assert levels(caplog, USER_LOGGER) == [logging.DEBUG]
