"""Check how authentication failures reach Home Assistant during setup."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components.eight_sleep import async_setup_entry
from custom_components.eight_sleep.pyEight.exceptions import RequestError


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (httpx.ConnectError("DNS lookup failed"), ConfigEntryNotReady),
        (httpx.ConnectTimeout("Connection timed out"), ConfigEntryNotReady),
        (httpx.ReadTimeout("Response timed out"), ConfigEntryNotReady),
        (RequestError("Service unavailable"), ConfigEntryNotReady),
        (ValueError("Unexpected error"), ValueError),
    ],
)
async def test_startup_auth_failure(failure, expected):
    """Retry transient login failures without masking unrelated errors."""
    entry = SimpleNamespace(data={"username": "user", "password": "password"})
    client = AsyncMock()
    client.post.side_effect = failure
    with (
        patch("custom_components.eight_sleep.async_get_clientsession"),
        patch("custom_components.eight_sleep.get_async_client", return_value=client),
        pytest.raises(expected) as exc,
    ):
        await async_setup_entry(MagicMock(), entry)

    client.post.assert_awaited_once()
    if expected is ConfigEntryNotReady:
        assert exc.value.__cause__ is failure
