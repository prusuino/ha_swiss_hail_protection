"""The shipped blueprint, run as a real automation."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.components import automation
from homeassistant.components.blueprint import models
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import yaml as yaml_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed, async_mock_service

FILE = Path(__file__).parent.parent / "blueprints" / "automation" / "hail_alarm_blinds.yaml"
ALARM = "binary_sensor.hail"
BLIND = "cover.living_room"


@pytest.fixture
async def calls(hass: HomeAssistant, request) -> dict[str, list]:
    """The blueprint as an automation; what it does with the blinds and says."""
    hass.states.async_set(ALARM, "unavailable")
    hass.states.async_set(BLIND, "open", {"current_position": 40})
    assert await async_setup_component(hass, "scene", {})
    await hass.async_block_till_done()
    result = {
        "up": async_mock_service(hass, "cover", "open_cover"),
        "back": async_mock_service(hass, "cover", "set_cover_position"),
        "alarm": async_mock_service(hass, "test", "alarm"),
        "cleared": async_mock_service(hass, "test", "cleared"),
    }
    blueprint = models.Blueprint(
        yaml_util.load_yaml(str(FILE)),
        expected_domain="automation",
        path=FILE.name,
        schema=automation.config.AUTOMATION_BLUEPRINT_SCHEMA,
    )
    assert blueprint.validate() is None
    with patch.object(models.DomainBlueprints, "_load_blueprint", return_value=blueprint):
        assert await async_setup_component(hass, "automation", {"automation": {
            "alias": "Hail",
            "use_blueprint": {"path": FILE.name, "input": {
                "alarm_sensor": ALARM,
                "covers": [BLIND],
                "restore": getattr(request, "param", True),
                "alarm_actions": [{"action": "test.alarm"}],
                "cleared_actions": [{"action": "test.cleared"}],
            }},
        }})
        await hass.async_block_till_done()
    assert hass.states.get("automation.hail").state == "on"
    return result


async def _state(hass: HomeAssistant, state: str, freezer, minutes: int = 0) -> None:
    hass.states.async_set(ALARM, state)
    await hass.async_block_till_done()
    if minutes:
        freezer.tick(timedelta(minutes=minutes))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


def _counts(calls: dict[str, list]) -> tuple[int, ...]:
    return tuple(len(calls[key]) for key in ("up", "back", "alarm", "cleared"))


async def test_alarm_and_all_clear(hass: HomeAssistant, calls, freezer) -> None:
    await _state(hass, "off", freezer, 16)
    assert _counts(calls) == (0, 0, 0, 0)  # the start is no all-clear
    await _state(hass, "on", freezer, 5)
    hass.states.async_set(BLIND, "open", {"current_position": 100})
    assert _counts(calls) == (1, 0, 1, 0)
    await _state(hass, "off", freezer, 5)
    assert _counts(calls) == (1, 0, 1, 0)  # hold time
    await _state(hass, "off", freezer, 11)
    assert _counts(calls) == (1, 1, 1, 1)
    assert calls["back"][0].data["position"] == 40


async def test_outage_during_the_alarm(hass: HomeAssistant, calls, freezer) -> None:
    await _state(hass, "off", freezer)
    await _state(hass, "on", freezer)
    hass.states.async_set(BLIND, "open", {"current_position": 100})
    await _state(hass, "unavailable", freezer, 60)
    assert _counts(calls) == (1, 0, 1, 0)  # no word from the source: stay up
    await _state(hass, "off", freezer, 16)
    assert _counts(calls) == (1, 1, 1, 1)
    # an outage without an alarm: nothing to clear
    await _state(hass, "unavailable", freezer, 10)
    await _state(hass, "off", freezer, 16)
    assert _counts(calls) == (1, 1, 1, 1)


@pytest.mark.parametrize("calls", [False], indirect=True)
async def test_without_restoring(hass: HomeAssistant, calls, freezer) -> None:
    await _state(hass, "on", freezer)
    hass.states.async_set(BLIND, "open", {"current_position": 100})
    await _state(hass, "off", freezer, 16)
    assert _counts(calls) == (1, 0, 1, 1)
