"""The shipped blueprint, run as a real automation."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.components import automation
from homeassistant.components.blueprint import models
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from homeassistant.util import yaml as yaml_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed, async_mock_service

FILE = Path(__file__).parent.parent / "blueprints" / "automation" / "hail_alarm_blinds.yaml"
ALARM = "binary_sensor.hail"
BLIND = "cover.living_room"


def _services(hass: HomeAssistant) -> dict[str, list]:
    return {
        "up": async_mock_service(hass, "cover", "open_cover"),
        "back": async_mock_service(hass, "cover", "set_cover_position"),
        "alarm": async_mock_service(hass, "test", "alarm"),
        "cleared": async_mock_service(hass, "test", "cleared"),
    }


async def _automation(hass: HomeAssistant, **inputs) -> None:
    """The blueprint as an automation with the given inputs."""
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
                "alarm_actions": [{"action": "test.alarm"}],
                "cleared_actions": [{"action": "test.cleared"}],
                **inputs,
            }},
        }})
        await hass.async_block_till_done()
    assert hass.states.get("automation.hail").state == "on"


async def _house(hass: HomeAssistant, alarm: str) -> None:
    hass.states.async_set(ALARM, alarm)
    hass.states.async_set(BLIND, "open", {"current_position": 40})
    assert await async_setup_component(hass, "scene", {})
    await hass.async_block_till_done()


@pytest.fixture
async def calls(hass: HomeAssistant, request) -> dict[str, list]:
    """The blueprint as an automation; what it does with the blinds and says."""
    await _house(hass, "unavailable")
    result = _services(hass)
    await _automation(hass, restore=getattr(request, "param", True))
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


@pytest.mark.parametrize(("alarm", "raised"), [("on", 1), ("off", 0), ("unavailable", 0), ("unknown", 0)])
async def test_alarm_already_on_when_home_assistant_starts(
    hass: HomeAssistant, freezer, alarm: str, raised: int
) -> None:
    hass.set_state(CoreState.not_running)
    await _house(hass, alarm)
    calls = _services(hass)
    await _automation(hass)
    assert _counts(calls) == (0, 0, 0, 0)
    await hass.async_start()
    await hass.async_block_till_done()
    assert _counts(calls) == (raised, 0, raised, 0)
    hass.states.async_set(BLIND, "open", {"current_position": 100})
    await _state(hass, "off", freezer, 16)
    assert _counts(calls) == (raised, raised, raised, raised)


async def test_reloading_the_automations(hass: HomeAssistant, calls, freezer) -> None:
    async def reloaded() -> None:
        hass.bus.async_fire("automation_reloaded")
        await hass.async_block_till_done()

    await _state(hass, "off", freezer)
    await reloaded()
    assert _counts(calls) == (0, 0, 0, 0)
    await _state(hass, "on", freezer)
    await reloaded()  # this alarm has been dealt with: the blinds are left alone
    assert _counts(calls) == (1, 0, 1, 0)


async def test_automation_created_during_an_alarm(hass: HomeAssistant) -> None:
    await _house(hass, "on")
    calls = _services(hass)
    await _automation(hass)
    assert _counts(calls) == (0, 0, 0, 0)
    hass.bus.async_fire("automation_reloaded")
    await hass.async_block_till_done()
    assert _counts(calls) == (1, 0, 1, 0)


async def test_no_data_from_the_radar_is_no_all_clear(hass: HomeAssistant, calls, freezer) -> None:
    await _state(hass, "on", freezer)
    await _state(hass, "unknown", freezer, 60)
    assert _counts(calls) == (1, 0, 1, 0)


async def test_new_alarm_does_not_wait_for_an_unfinished_run(hass: HomeAssistant, freezer) -> None:
    """The all-clear steps are still waiting when the hail comes back."""
    await _house(hass, "off")
    calls = _services(hass)
    waiting = asyncio.Event()

    async def wait(call) -> None:
        waiting.set()
        await asyncio.Event().wait()  # an answer that never comes

    async def settle() -> None:  # async_block_till_done would wait for the run as well
        for _ in range(50):
            await asyncio.sleep(0)

    hass.services.async_register("test", "wait", wait)
    await _automation(hass, cleared_actions=[{"action": "test.wait"}, {"action": "test.cleared"}])
    await _state(hass, "on", freezer)
    hass.states.async_set(BLIND, "open", {"current_position": 100})
    hass.states.async_set(ALARM, "off")
    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass)
    await settle()
    assert waiting.is_set() and _counts(calls) == (1, 1, 1, 0)
    # a trigger with nothing to do leaves the running steps alone
    hass.bus.async_fire("automation_reloaded")
    await settle()
    assert hass.states.get("automation.hail").attributes["current"] == 1
    hass.states.async_set(ALARM, "on")
    await settle()
    assert _counts(calls) == (2, 1, 2, 0)
    await hass.async_block_till_done()
    assert hass.states.get("automation.hail").attributes["current"] == 0  # the old run is gone


async def test_failing_blind_does_not_suppress_the_message(hass: HomeAssistant, freezer) -> None:
    await _house(hass, "off")
    calls = _services(hass)

    async def fail(call) -> None:
        raise HomeAssistantError("motor blocked")

    hass.services.async_register("cover", "open_cover", fail)
    hass.services.async_register("cover", "set_cover_position", fail)
    await _automation(hass)
    await _state(hass, "on", freezer)
    hass.states.async_set(BLIND, "open", {"current_position": 100})
    assert len(calls["alarm"]) == 1
    await _state(hass, "off", freezer, 16)
    assert len(calls["cleared"]) == 1
    assert hass.states.get("scene.hail_blinds_hail") is None
