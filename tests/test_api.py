"""The VKF client against a faked service: the state code, the errors the
service names, and that no message ever carries the request URL (it holds
the device serial)."""
from __future__ import annotations

import aiohttp
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.swiss_hail_protection.api import (
    HailApiCommunicationError,
    HailApiDeviceNotFoundError,
    HailApiError,
    HailApiTooManyPollsError,
    HailApiVendorError,
    async_poll_state,
)
from custom_components.swiss_hail_protection.const import VKF_API_BASE_URL

from .common import SERIAL

URL = f"{VKF_API_BASE_URL}/{SERIAL}/poll"


async def _poll(hass: HomeAssistant) -> int:
    return await async_poll_state(async_get_clientsession(hass), SERIAL, 42)


@pytest.mark.parametrize("code", [0, 1, 2, 7])
async def test_state_code_is_returned_as_it_is(hass: HomeAssistant, aioclient_mock, code: int) -> None:
    aioclient_mock.get(URL, json={"currentState": code})
    assert await _poll(hass) == code
    assert aioclient_mock.call_count == 1


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (404, None, HailApiVendorError),  # a web server's 404, not the service's word
        (404, {"exception": "DeviceNotFoundException"}, HailApiDeviceNotFoundError),
        (400, {"exception": "HardwareTypeException", "message": "x"}, HailApiDeviceNotFoundError),
        (400, {"exception": "DeviceNotFoundException", "message": "x"}, HailApiDeviceNotFoundError),
        (429, None, HailApiTooManyPollsError),
        (400, {"exception": "TooManyPollsException", "message": "x"}, HailApiTooManyPollsError),
        (500, {"exception": "SomethingElseException"}, HailApiVendorError),
        (503, None, HailApiVendorError),
    ],
)
async def test_error_answers(hass: HomeAssistant, aioclient_mock, status: int, body, error) -> None:
    if body is None:
        aioclient_mock.get(URL, status=status, text="<html>not json</html>")
    else:
        aioclient_mock.get(URL, status=status, json=body)
    with pytest.raises(error) as raised:
        await _poll(hass)
    assert SERIAL not in str(raised.value)


async def test_vendor_error_keeps_status_and_name(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(URL, status=500, json={"exception": "SomethingElseException"})
    with pytest.raises(HailApiVendorError) as raised:
        await _poll(hass)
    assert raised.value.status == 500
    assert raised.value.exception_name == "SomethingElseException"
    assert str(raised.value) == "HTTP 500 SomethingElseException"


async def test_timeout_and_connection_errors_hide_the_url(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(URL, exc=TimeoutError())
    with pytest.raises(HailApiCommunicationError, match="timeout"):
        await _poll(hass)
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, exc=aiohttp.ClientConnectionError(f"cannot connect to {URL}"))
    with pytest.raises(HailApiCommunicationError) as raised:
        await _poll(hass)
    assert str(raised.value) == "ClientConnectionError"


@pytest.mark.parametrize("body", [{"currentState": "1"}, {"state": 1}, [1], "not json"])
async def test_answer_without_a_state_code(hass: HomeAssistant, aioclient_mock, body) -> None:
    if isinstance(body, str):
        aioclient_mock.get(URL, text=body)
    else:
        aioclient_mock.get(URL, json=body)
    with pytest.raises(HailApiError, match="currentState missing"):
        await _poll(hass)
