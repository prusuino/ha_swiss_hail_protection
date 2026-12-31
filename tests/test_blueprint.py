"""The shipped blueprint, run as a real automation."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.components import automation
from homeassistant.components.blueprint import models
from homeassistant.core import CoreState, HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util import yaml as yaml_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed, async_mock_service, mock_restore_cache

FILE = Path(__file__).parent.parent / "blueprints" / "automation" / "hail_alarm_blinds.yaml"
ALARM = "binary_sensor.hail"
BLIND = "cover.living_room"


async def _settle() -> None:
    """Let everything run that can. async_block_till_done would wait for the
    end of a run that is in its delay, and the clock stands still."""
    for _ in range(50):
        await asyncio.sleep(0)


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
    await _settle()
    if minutes:
        freezer.tick(timedelta(minutes=minutes))
        async_fire_time_changed(hass)
        await _settle()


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
    await _settle()
    assert _counts(calls) == (raised, 0, raised, 0)
    hass.states.async_set(BLIND, "open", {"current_position": 100})
    await _state(hass, "off", freezer, 16)
    assert _counts(calls) == (raised, raised, raised, raised)


async def test_reloading_the_automations(hass: HomeAssistant, calls, freezer) -> None:
    async def reloaded() -> None:
        hass.bus.async_fire("automation_reloaded")
        await _settle()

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
    await _settle()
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

    hass.services.async_register("test", "wait", wait)
    await _automation(hass, cleared_actions=[{"action": "test.wait"}, {"action": "test.cleared"}])
    await _state(hass, "on", freezer)
    hass.states.async_set(BLIND, "open", {"current_position": 100})
    hass.states.async_set(ALARM, "off")
    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass)
    await _settle()
    assert waiting.is_set() and _counts(calls) == (1, 1, 1, 0)
    # a trigger with nothing to do leaves the running steps alone
    hass.bus.async_fire("automation_reloaded")
    await _settle()
    assert hass.states.get("automation.hail").attributes["current"] == 1
    hass.states.async_set(ALARM, "on")
    await _settle()
    assert _counts(calls) == (2, 1, 2, 0)
    await _settle()
    assert hass.states.get("automation.hail").attributes["current"] == 1  # the old run is gone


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


# The all-clear that came while Home Assistant was down: the sensor tells when
# the last alarm began and ended, the automation remembers its last run.
BEGAN = datetime(2026, 7, 1, 15, 0, tzinfo=UTC)
ENDED = BEGAN + timedelta(minutes=50)  # the first reading after the restart


async def _restart(hass: HomeAssistant, last_run: datetime | None, times: dict) -> dict[str, list]:
    """Home Assistant starts at ENDED, with what it remembers of before."""
    hass.set_state(CoreState.not_running)
    attributes = {"last_triggered": last_run.isoformat() if last_run else None}
    mock_restore_cache(hass, [State("automation.hail", "on", attributes)])
    await _house(hass, "off")
    hass.states.async_set(ALARM, "off", times)
    calls = _services(hass)
    await _automation(hass)
    await hass.async_start()
    await _settle()
    return calls


async def _pass(hass: HomeAssistant, freezer, minutes: int) -> None:
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await _settle()


async def test_an_alarm_that_ended_while_home_assistant_was_down(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(ENDED + timedelta(seconds=20))
    times = {"last_alarm": BEGAN.isoformat(), "last_alarm_ended": ENDED.isoformat()}
    calls = await _restart(hass, BEGAN + timedelta(seconds=1), times)
    assert _counts(calls) == (0, 0, 0, 0)  # the hold time counts here as well
    await _pass(hass, freezer, 16)
    assert _counts(calls) == (0, 0, 0, 1)  # the snapshot is gone: the blinds stay, the message goes out
    # and only once
    hass.bus.async_fire("automation_reloaded")
    await _settle()
    await _pass(hass, freezer, 60)
    assert _counts(calls) == (0, 0, 0, 1)


async def test_hail_again_during_the_hold_time_after_a_start(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(ENDED + timedelta(seconds=20))
    times = {"last_alarm": BEGAN.isoformat(), "last_alarm_ended": ENDED.isoformat()}
    calls = await _restart(hass, BEGAN + timedelta(seconds=1), times)
    hass.states.async_set(ALARM, "on", {"last_alarm": dt_util.utcnow().isoformat(), "last_alarm_ended": None})
    await _settle()
    await _pass(hass, freezer, 30)
    assert _counts(calls) == (1, 0, 1, 0)


@pytest.mark.parametrize(
    ("last_run", "times"),
    [
        (BEGAN, {}),  # an older version of the integration
        (BEGAN + timedelta(minutes=66), {"last_alarm": BEGAN.isoformat(), "last_alarm_ended": ENDED.isoformat()}),  # cleared already
        (None, {"last_alarm": BEGAN.isoformat(), "last_alarm_ended": ENDED.isoformat()}),  # the automation is new
        (BEGAN - timedelta(days=30), {"last_alarm": BEGAN.isoformat(), "last_alarm_ended": ENDED.isoformat()}),  # it was off then
    ],
)
async def test_a_start_without_an_alarm_to_clear(hass: HomeAssistant, freezer, last_run, times) -> None:
    freezer.move_to(BEGAN + timedelta(hours=5))
    calls = await _restart(hass, last_run, times)
    await _pass(hass, freezer, 60)
    assert _counts(calls) == (0, 0, 0, 0)


async def test_a_reload_of_the_automations_during_the_hold_time(hass: HomeAssistant, calls, freezer) -> None:
    """The reload takes the running hold time with it: it starts again, and the positions are still known."""
    freezer.move_to(BEGAN)
    hass.states.async_set(ALARM, "on", {"last_alarm": BEGAN.isoformat(), "last_alarm_ended": None})
    await _settle()
    hass.states.async_set(BLIND, "open", {"current_position": 100})
    freezer.move_to(ENDED)
    hass.states.async_set(ALARM, "off", {"last_alarm": BEGAN.isoformat(), "last_alarm_ended": ENDED.isoformat()})
    await _settle()
    await _pass(hass, freezer, 5)
    hass.bus.async_fire("automation_reloaded")
    await _settle()
    assert _counts(calls) == (1, 0, 1, 0)
    await _pass(hass, freezer, 16)
    assert _counts(calls) == (1, 1, 1, 1)
    assert calls["back"][0].data["position"] == 40


# --- a blind that is not up ----------------------------------------------------


@pytest.mark.parametrize(
    ("state", "attributes", "reported"),
    [
        ("open", {"current_position": 100}, False),
        ("open", {"current_position": 97}, False),  # some never report the full 100
        ("open", {"current_position": 60}, True),  # stuck half-way
        ("closed", {"current_position": 0}, True),
        ("opening", {"current_position": 30}, True),
        ("closed", {}, True),
        ("closed", {"assumed_state": True}, False),
        ("open", {}, False),
        ("unknown", {}, False),  # does not tell where it is
        ("unavailable", {}, True),
    ],
)
async def test_a_blind_that_is_not_up(hass: HomeAssistant, freezer, state: str, attributes: dict, reported: bool) -> None:
    await _house(hass, "off")
    calls = _services(hass)
    said = async_mock_service(hass, "test", "not_up")
    hass.states.async_set("cover.kitchen", "open", {"current_position": 100, "friendly_name": "Kitchen"})
    await _automation(
        hass,
        covers=[BLIND, "cover.kitchen"],
        not_up_actions=[{"action": "test.not_up", "data": {"message": "Not up: {{ blinds_not_up }}"}}],
    )
    await _state(hass, "on", freezer)
    hass.states.async_set(BLIND, state, {"friendly_name": "Living room", **attributes})
    assert _counts(calls) == (1, 0, 1, 0)  # the message of the alarm does not wait
    await _pass(hass, freezer, 2)
    assert not said  # still time to get up
    await _pass(hass, freezer, 2)
    assert [call.data["message"] for call in said] == (["Not up: Living room"] if reported else [])
    assert hass.states.get("automation.hail").attributes["current"] == 0
    await _state(hass, "off", freezer, 16)
    assert calls["cleared"]


async def test_the_look_at_the_blinds_does_not_wait_for_the_steps_of_the_alarm(hass: HomeAssistant, freezer) -> None:
    await _house(hass, "off")
    calls = _services(hass)
    said = async_mock_service(hass, "test", "not_up")
    await _automation(
        hass,
        alarm_actions=[{"action": "test.alarm"}, {"delay": {"hours": 1}}, {"action": "test.alarm"}],
        not_up_actions=[{"action": "test.not_up"}],
        check_after={"minutes": 5},
    )
    await _state(hass, "on", freezer, 4)
    assert len(calls["alarm"]) == 1 and not said
    await _pass(hass, freezer, 2)
    assert len(said) == 1  # it has stayed at 40 %
    # the all-clear stops what still waits
    await _state(hass, "off", freezer, 16)
    await _pass(hass, freezer, 60)
    assert _counts(calls) == (1, 0, 1, 1) and len(said) == 1  # it never left its place


async def test_no_word_about_the_blinds_after_an_early_all_clear(hass: HomeAssistant, freezer) -> None:
    await _house(hass, "off")
    said = async_mock_service(hass, "test", "not_up")
    _services(hass)
    await _automation(hass, hold_time={"minutes": 1}, not_up_actions=[{"action": "test.not_up"}])
    await _state(hass, "on", freezer)
    await _state(hass, "off", freezer, 2)  # restored: being down is right again
    await _pass(hass, freezer, 10)
    assert not said
