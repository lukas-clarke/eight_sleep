import logging
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)

from custom_components.eight_sleep import _update_failed_on_request_error
from custom_components.eight_sleep.pyEight.exceptions import RequestError

LOGGER = logging.getLogger("custom_components.eight_sleep.test")


@pytest.mark.asyncio
async def test_request_error_becomes_update_failed():
    update = AsyncMock(side_effect=RequestError("Network/Connection error", status=None))

    with pytest.raises(UpdateFailed) as raised:
        await _update_failed_on_request_error(update)()

    assert isinstance(raised.value.__cause__, RequestError)


@pytest.mark.asyncio
async def test_other_errors_are_not_wrapped():
    update = AsyncMock(side_effect=KeyError("result"))

    with pytest.raises(KeyError):
        await _update_failed_on_request_error(update)()


@pytest.mark.asyncio
async def test_successful_update_passes_through():
    update = AsyncMock(return_value=None)

    await _update_failed_on_request_error(update)()

    update.assert_awaited_once()


async def test_coordinator_logs_one_line_without_traceback(hass, caplog):
    update = AsyncMock(side_effect=RequestError("Network/Connection error"))
    coordinator = DataUpdateCoordinator(
        hass,
        LOGGER,
        config_entry=None,
        name="eight_sleep_device",
        update_interval=timedelta(seconds=60),
        update_method=_update_failed_on_request_error(update),
    )

    with caplog.at_level(logging.INFO, logger=LOGGER.name):
        await coordinator.async_refresh()
        await coordinator.async_refresh()
        update.side_effect = None
        await coordinator.async_refresh()

    records = [r for r in caplog.records if r.name == LOGGER.name]
    assert [(r.levelno, r.getMessage()) for r in records] == [
        (logging.ERROR, "Error fetching eight_sleep_device data: Network/Connection error"),
        (logging.INFO, "Fetching eight_sleep_device data recovered"),
    ]
    assert all(r.exc_info is None for r in records)
    assert coordinator.last_update_success
