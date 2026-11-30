"""Small parts: the dashboard file, names and texts, the conditions, and the
behaviour on a Home Assistant too old for triggers and conditions."""
from __future__ import annotations

import importlib
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.swiss_hail_protection import condition, trigger
from custom_components.swiss_hail_protection.const import DOMAIN, SOURCE_METEOSWISS, SOURCE_VKF
from custom_components.swiss_hail_protection.device import display_radius, entry_title
from custom_components.swiss_hail_protection.frontend import (
    FRONTEND_URL_BASE,
    STRATEGY_URL,
    async_serve_frontend,
)
from custom_components.swiss_hail_protection.localization import t

# ----- dashboard file -----------------------------------------------------------


async def test_dashboard_file_is_served_once() -> None:
    hass = SimpleNamespace(data={})
    with patch("custom_components.swiss_hail_protection.frontend.async_serve_files") as serve:
        await async_serve_frontend(hass)
        await async_serve_frontend(hass)  # a second entry
    serve.assert_awaited_once()
    assert serve.await_args.args[0] is hass
    assert serve.await_args.args[1] == FRONTEND_URL_BASE
    assert serve.await_args.args[2].name == "frontend"


async def test_failed_registration_is_tried_again() -> None:
    hass = SimpleNamespace(data={})
    with patch(
        "custom_components.swiss_hail_protection.frontend.async_serve_files",
        side_effect=RuntimeError("no http"),
    ) as serve:
        with pytest.raises(RuntimeError):
            await async_serve_frontend(hass)
        serve.side_effect = None
        await async_serve_frontend(hass)
    assert serve.await_count == 2


async def test_dashboard_file_is_checked_on_every_load(hass: HomeAssistant, hass_client_no_auth) -> None:
    assert await async_setup_component(hass, "http", {})
    await async_serve_frontend(hass)
    client = await hass_client_no_auth()
    response = await client.get(STRATEGY_URL)
    assert response.status == 200
    assert response.headers["Cache-Control"] == "no-cache"
    assert "swiss-hail-protection" in await response.text()


# ----- names and texts ----------------------------------------------------------


def test_radius_in_names() -> None:
    assert display_radius(10.0) == "10"
    assert display_radius(7.5) == "7.5"
    assert display_radius("12") == "12"
    assert display_radius(None) == "None"
    assert display_radius("wide") == "wide"


def test_texts_follow_the_language(hass: HomeAssistant) -> None:
    hass.config.language = "de-CH"
    assert t("probability_sensor_name", hass) == "Hagelwahrscheinlichkeit"
    assert "7.5" in entry_title(hass, SOURCE_METEOSWISS, {"radius_km": 7.5})
    hass.config.language = "es"  # not translated: English
    assert t("probability_sensor_name", hass) == "Hail Probability"
    assert t("no_such_text", hass) == "no_such_text"
    assert entry_title(hass, SOURCE_VKF, {"device_id": "A1B2C3D4E5F6"}).isascii()
    assert "A1B2C3D4E5F6" not in entry_title(hass, SOURCE_VKF, {"device_id": "A1B2C3D4E5F6"})


# ----- conditions ---------------------------------------------------------------


def _alarm(hass: HomeAssistant, platform: str = DOMAIN, name: str = "hail") -> str:
    return er.async_get(hass).async_get_or_create(
        "binary_sensor", platform, f"entry_{name}", suggested_object_id=name, original_device_class="safety"
    ).entity_id


async def _passes(hass: HomeAssistant, name: str, entity_ids) -> list:
    calls = async_mock_service(hass, "test", name)
    assert await async_setup_component(hass, "automation", {"automation": {
        "alias": name, "trigger": {"trigger": "event", "event_type": "check_now"},
        "condition": {"condition": f"swiss_hail_protection.{name}", "target": {"entity_id": entity_ids}},
        "action": {"action": f"test.{name}"},
    }})
    await hass.async_block_till_done()
    assert hass.states.get(f"automation.{name}") is not None, "the automation was rejected"
    return calls


async def _check(hass: HomeAssistant, calls: list) -> bool:
    before = len(calls)
    hass.bus.async_fire("check_now")
    await hass.async_block_till_done()
    return len(calls) > before


async def test_condition_alarm_active_ignores_other_integrations(hass: HomeAssistant, enable_custom_integrations) -> None:
    assert set(await condition.async_get_conditions(hass)) == {"is_alarm_active", "is_alarm_inactive"}
    alarm = _alarm(hass)
    foreign = _alarm(hass, "another_integration", "smoke")
    hass.states.async_set(alarm, "off", {"device_class": "safety"})
    hass.states.async_set(foreign, "on", {"device_class": "safety"})
    calls = await _passes(hass, "is_alarm_active", [alarm, foreign])
    assert await _check(hass, calls) is False  # the smoke detector is not ours
    hass.states.async_set(alarm, "on", {"device_class": "safety"})
    assert await _check(hass, calls) is True


async def test_condition_alarm_inactive(hass: HomeAssistant, enable_custom_integrations) -> None:
    alarm = _alarm(hass)
    hass.states.async_set(alarm, "on", {"device_class": "safety"})
    calls = await _passes(hass, "is_alarm_inactive", alarm)
    assert await _check(hass, calls) is False
    hass.states.async_set(alarm, "off", {"device_class": "safety"})
    assert await _check(hass, calls) is True


# ----- an older Home Assistant ----------------------------------------------------


@pytest.mark.parametrize(("module", "attribute"), [(trigger, "TRIGGERS"), (condition, "CONDITIONS")])
def test_old_home_assistant_offers_nothing_and_still_loads(monkeypatch, module, attribute: str) -> None:
    try:
        monkeypatch.setitem(sys.modules, "homeassistant.helpers.automation", None)  # the import fails
        assert getattr(importlib.reload(module), attribute) == {}
    finally:
        monkeypatch.undo()
        assert getattr(importlib.reload(module), attribute)
