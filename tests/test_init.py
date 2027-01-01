"""Whole entries from setup to unload: what the entities show for the VKF
signal and for the radar, what happens while a source is silent, and what a
failed setup leads to."""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.swiss_hail_protection.api import (
    HailApiCommunicationError,
    HailApiDeviceNotFoundError,
    HailApiTooManyPollsError,
)
from custom_components.swiss_hail_protection.const import (
    DOMAIN,
    METEOSWISS_MESHS_RETRY_SECONDS,
    OPT_METEOSWISS_MESHS_SUFFIX,
    OPT_METEOSWISS_POH_SUFFIX,
    VERSION,
)
from custom_components.swiss_hail_protection.meteoswiss import (
    MeteoSwissCommunicationError,
    MeteoSwissDecodeError,
    MeteoSwissNoDataError,
    RadarEvaluation,
)

from .common import CALM, COORD, HAIL, SERIAL, SLOT, radar_entry, refresh, setup, state_of, vkf_entry


def _radar(evaluation=HAIL, **kwargs):
    fetch = patch(COORD + "async_fetch_latest_products", **(kwargs or {"return_value": (SLOT, b"poh", b"meshs")}))
    return fetch, patch(COORD + "meteoswiss.evaluate", return_value=evaluation)


# ----- VKF signal ---------------------------------------------------------------


async def test_vkf_entry_from_setup_to_unload(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = vkf_entry(hass)
    with patch(COORD + "async_poll_state", return_value=0) as poll:
        await setup(hass, entry)
        assert entry.state is ConfigEntryState.LOADED
        assert len(er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)) == 2

        alarm = state_of(hass, entry, "alarm", "binary_sensor")
        assert alarm.state == "off"
        assert alarm.attributes["device_class"] == "safety"
        assert (alarm.attributes["source"], alarm.attributes["state_code"], alarm.attributes["test_alarm"]) == ("vkf", 0, False)
        status = state_of(hass, entry, "status")
        assert status.state == "no_hail"
        assert status.attributes["state_code"] == 0

        poll.return_value = 1
        await refresh(hass, entry)
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "on"
        assert state_of(hass, entry, "status").state == "hail"

        poll.return_value = 2  # the VKF function test: the building has to react like for real hail
        await refresh(hass, entry)
        alarm = state_of(hass, entry, "alarm", "binary_sensor")
        assert (alarm.state, alarm.attributes["test_alarm"]) == ("on", True)
        assert state_of(hass, entry, "status").state == "test_alarm"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert state_of(hass, entry, "alarm", "binary_sensor").state == "unavailable"


async def test_vkf_device_shows_the_version_but_never_the_serial(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = vkf_entry(hass, title=f"VKF {SERIAL}")  # a title as written before 1.1.2
    with patch(COORD + "async_poll_state", return_value=0):
        await setup(hass, entry)
    assert SERIAL not in entry.title
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    assert device.sw_version == VERSION
    assert SERIAL not in device.name
    assert state_of(hass, entry, "alarm", "binary_sensor").entity_id.endswith(entry.entry_id[-4:].lower())


async def test_vkf_undocumented_state_code_raises_the_alarm(hass: HomeAssistant, enable_custom_integrations, caplog) -> None:
    entry = vkf_entry(hass)
    with patch(COORD + "async_poll_state", return_value=7), caplog.at_level(logging.WARNING):
        await setup(hass, entry)
        await refresh(hass, entry)
    assert state_of(hass, entry, "alarm", "binary_sensor").state == "on"
    assert state_of(hass, entry, "status").state == "unknown"
    assert sum("undocumented state 7" in record.message for record in caplog.records) == 1  # said once, not every two minutes


def _reauth_flows(hass: HomeAssistant) -> int:
    return sum(flow["context"]["source"] == SOURCE_REAUTH for flow in hass.config_entries.flow.async_progress())


NOT_FOUND = HailApiDeviceNotFoundError("DeviceNotFoundException")


async def test_vkf_denied_device_is_polled_on_and_recovers(
    hass: HomeAssistant, enable_custom_integrations, freezer
) -> None:
    """Issue #3: one "device not found" ended the polling until the user acted."""
    entry = vkf_entry(hass)
    issue_id = f"not_recognised_{entry.entry_id}"

    async def later(seconds: int) -> None:
        freezer.tick(seconds)
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)

    with patch(COORD + "async_poll_state", return_value=0) as poll:
        await setup(hass, entry)
        poll.side_effect = NOT_FOUND
        await later(125)
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "unavailable"
        assert _reauth_flows(hass) == 0
        polls = poll.call_count
        await later(125)
        await later(125)
        assert poll.call_count == polls + 2  # goes on by itself
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

        poll.side_effect, poll.return_value = None, 1
        await later(125)
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "on"
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None

        # hours later: the earlier episode does not count
        poll.side_effect = NOT_FOUND
        await later(7 * 3600)
        assert _reauth_flows(hass) == 0
        # six hours at a stretch: now ask, once, and poll on
        await later(6 * 3600 + 10)
        assert _reauth_flows(hass) == 1
        polls = poll.call_count
        await later(125)
        assert poll.call_count == polls + 1 and _reauth_flows(hass) == 1

        # it was the service after all
        poll.side_effect, poll.return_value = None, 0
        await later(125)
        assert _reauth_flows(hass) == 0
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "off"


async def test_vkf_denied_device_at_the_start_is_polled_as_usual(
    hass: HomeAssistant, enable_custom_integrations, freezer
) -> None:
    """A failed setup would be retried up to ten minutes apart."""
    entry = vkf_entry(hass)
    with patch(COORD + "async_poll_state", side_effect=NOT_FOUND) as poll:
        await setup(hass, entry)
        assert entry.state is ConfigEntryState.LOADED
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "unavailable"
        assert _reauth_flows(hass) == 0
        # the time counts on over a reload
        freezer.tick(6 * 3600 + 10)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert _reauth_flows(hass) == 1

        poll.side_effect, poll.return_value = None, 1
        freezer.tick(125)
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "on"
        assert _reauth_flows(hass) == 0


async def test_vkf_quota_used_up_at_the_start_does_not_fail_the_setup(
    hass: HomeAssistant, enable_custom_integrations
) -> None:
    entry = vkf_entry(hass)
    with patch(COORD + "async_poll_state", side_effect=HailApiTooManyPollsError("TooManyPollsException")) as poll:
        await setup(hass, entry)
        assert entry.state is ConfigEntryState.LOADED
        poll.side_effect, poll.return_value = None, 0
        await refresh(hass, entry)
    assert state_of(hass, entry, "alarm", "binary_sensor").state == "off"


async def test_vkf_service_down_at_setup_is_polled_as_usual(
    hass: HomeAssistant, enable_custom_integrations, freezer
) -> None:
    """After a power cut the router may be slower than Home Assistant."""
    entry = vkf_entry(hass)
    with patch(COORD + "async_poll_state", side_effect=HailApiCommunicationError("timeout")) as poll:
        await setup(hass, entry)
        assert entry.state is ConfigEntryState.LOADED
        for _ in range(5):
            freezer.tick(125)
            async_fire_time_changed(hass)
            await hass.async_block_till_done(wait_background_tasks=True)
        assert poll.call_count == 6
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "unavailable"
        poll.side_effect, poll.return_value = None, 1
        freezer.tick(125)
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "on"


async def test_vkf_quota_and_unload_withdraws_the_notice(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = vkf_entry(hass)
    with patch(COORD + "async_poll_state", return_value=0) as poll:
        await setup(hass, entry)
        poll.side_effect = HailApiTooManyPollsError("TooManyPollsException")
        for _ in range(3):
            await refresh(hass, entry)
    assert "quota" in str(entry.runtime_data.last_exception)
    assert state_of(hass, entry, "alarm", "binary_sensor").state == "unavailable"
    assert state_of(hass, entry, "status").state == "unavailable"
    issue_id = f"unreachable_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


# ----- MeteoSwiss radar ---------------------------------------------------------


async def test_radar_entry_with_hail(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = radar_entry(hass)
    fetch, evaluate = _radar()
    with fetch, evaluate:
        await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert len(er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)) == 5

    alarm = state_of(hass, entry, "alarm", "binary_sensor")
    assert alarm.state == "on"
    assert alarm.attributes["source"] == "meteoswiss"
    assert (alarm.attributes["poh_max"], alarm.attributes["poh_home"], alarm.attributes["meshs_max"]) == (92.0, 35.0, 25.0)
    assert (alarm.attributes["hail_cells"], alarm.attributes["nearest_hail_km"]) == (3, 4.2)
    assert (alarm.attributes["radius_km"], alarm.attributes["poh_threshold"]) == (10, 80)
    assert alarm.attributes["radar_time"] == SLOT

    status = state_of(hass, entry, "status")
    assert (status.state, status.attributes["radar_time"]) == ("hail", SLOT)
    probability = state_of(hass, entry, "probability")
    assert (probability.state, probability.attributes["unit_of_measurement"]) == ("92.0", "%")
    assert (probability.attributes["poh_home"], probability.attributes["hail_cells"]) == (35.0, 3)
    size = state_of(hass, entry, "hail_size")
    assert (size.state, size.attributes["unit_of_measurement"]) == ("25.0", "mm")
    assert state_of(hass, entry, "radar_time").state == SLOT.isoformat()

    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    assert "10" in device.name  # the radius is part of the name


def _late_hail_size(hass: HomeAssistant, file: bytes | None | Exception):
    """The slot comes without its hail-size file; `file` is what a later request for it gets."""

    def evaluate(poh, meshs, *_args):
        return HAIL if meshs is not None else RadarEvaluation(35.0, 92.0, None, 3, 4.2, True)

    kwargs = {"side_effect": file} if isinstance(file, Exception) else {"return_value": file}
    return (
        patch(COORD + "async_fetch_latest_products", return_value=(SLOT, b"poh", None)),
        patch(COORD + "meteoswiss.evaluate", side_effect=evaluate),
        patch(COORD + "meteoswiss.async_download", **kwargs),
    )


async def _a_minute_later(hass: HomeAssistant, freezer) -> None:
    freezer.tick(METEOSWISS_MESHS_RETRY_SECONDS + 1)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_radar_hail_size_file_that_comes_late_is_fetched_once_more(hass: HomeAssistant, enable_custom_integrations, freezer) -> None:
    entry = radar_entry(hass)
    fetch, evaluate, download = _late_hail_size(hass, b"meshs")
    with fetch as fetched, evaluate, download as downloaded:
        await setup(hass, entry)
        # the alarm does not wait for the second file
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "on"
        assert state_of(hass, entry, "probability").state == "92.0"
        assert state_of(hass, entry, "hail_size").state == "unknown"
        downloaded.assert_not_called()

        await _a_minute_later(hass, freezer)
        assert downloaded.call_count == 1
        assert downloaded.call_args.args[1].endswith("/20260715-ch/mzc261961435rl.850.h5")
        assert state_of(hass, entry, "hail_size").state == "25.0"
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "on"
        assert state_of(hass, entry, "alarm", "binary_sensor").attributes["meshs_max"] == 25.0
        assert state_of(hass, entry, "radar_time").state == SLOT.isoformat()
        assert fetched.call_count == 1  # no second read of the slot itself, and the slot stays done

        await _a_minute_later(hass, freezer)
        assert downloaded.call_count == 1  # once, not again and again


@pytest.mark.parametrize("file", [None, MeteoSwissCommunicationError("timeout")])
async def test_radar_hail_size_file_that_never_comes(hass: HomeAssistant, enable_custom_integrations, freezer, file) -> None:
    entry = radar_entry(hass)
    fetch, evaluate, download = _late_hail_size(hass, file)
    with fetch, evaluate, download as downloaded:
        await setup(hass, entry)
        await _a_minute_later(hass, freezer)
        assert downloaded.call_count == 1
        await _a_minute_later(hass, freezer)
        assert downloaded.call_count == 1
    assert state_of(hass, entry, "hail_size").state == "unknown"
    assert state_of(hass, entry, "alarm", "binary_sensor").state == "on"
    assert entry.runtime_data.last_update_success is True
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"unreachable_{entry.entry_id}") is None


async def test_radar_late_hail_size_is_not_asked_for_after_a_newer_slot_or_an_unload(hass: HomeAssistant, enable_custom_integrations, freezer) -> None:
    entry = radar_entry(hass)
    fetch, evaluate, download = _late_hail_size(hass, b"meshs")
    with fetch as fetched, evaluate, download as downloaded:
        await setup(hass, entry)
        # the next slot comes complete before the minute is over
        fetched.return_value = (SLOT + timedelta(minutes=5), b"poh", b"meshs")
        await refresh(hass, entry)
        assert state_of(hass, entry, "hail_size").state == "25.0"
        await _a_minute_later(hass, freezer)
        downloaded.assert_not_called()

        fetched.return_value = (SLOT + timedelta(minutes=10), b"poh", None)
        await refresh(hass, entry)
        assert state_of(hass, entry, "hail_size").state == "unknown"
        assert await hass.config_entries.async_unload(entry.entry_id)
        await _a_minute_later(hass, freezer)
        downloaded.assert_not_called()


async def test_radar_remembers_the_file_names_and_skips_a_known_slot(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = radar_entry(hass)
    fetch, evaluate = _radar(CALM)
    with fetch as fetched, evaluate as evaluated:
        await setup(hass, entry)
        assert entry.options == {OPT_METEOSWISS_POH_SUFFIX: "rl.845.h5", OPT_METEOSWISS_MESHS_SUFFIX: "rl.850.h5"}
        assert state_of(hass, entry, "status").state == "no_hail"
        await refresh(hass, entry)  # the same names again: nothing to write
        assert evaluated.call_count == 2
        assert fetched.call_args.kwargs["skip_slot"] == SLOT

        fetched.return_value = (SLOT, None, None)  # nothing newer than what is shown
        await refresh(hass, entry)
        assert evaluated.call_count == 2
    assert entry.runtime_data.last_update_success is True
    assert state_of(hass, entry, "alarm", "binary_sensor").state == "off"


async def test_radar_outage_keeps_the_time_of_the_last_product(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = radar_entry(hass)
    fetch, evaluate = _radar()
    with fetch as fetched, evaluate:
        await setup(hass, entry)
        fetched.side_effect = MeteoSwissCommunicationError("timeout")
        for _ in range(3):
            await refresh(hass, entry)
    assert state_of(hass, entry, "alarm", "binary_sensor").state == "unavailable"
    assert state_of(hass, entry, "probability").state == "unavailable"
    assert state_of(hass, entry, "radar_time").state == SLOT.isoformat()  # shows how old the last product is
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"unreachable_{entry.entry_id}") is not None


async def test_radar_publication_gap_at_setup_does_not_fail_it(hass: HomeAssistant, enable_custom_integrations, caplog) -> None:
    entry = radar_entry(hass)
    fetch, evaluate = _radar(side_effect=MeteoSwissNoDataError("gap"))
    with fetch as fetched, evaluate, caplog.at_level(logging.WARNING):
        await setup(hass, entry)
        assert entry.state is ConfigEntryState.LOADED
        assert "the entities stay unavailable until the source delivers again" in caplog.text
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "unavailable"
        assert state_of(hass, entry, "radar_time").state == "unavailable"  # there never was a product

        fetched.side_effect = None
        fetched.return_value = (SLOT, b"poh", b"meshs")
        await refresh(hass, entry)
    assert state_of(hass, entry, "alarm", "binary_sensor").state == "on"
    assert state_of(hass, entry, "radar_time").state == SLOT.isoformat()


async def test_radar_failure_at_setup_does_not_fail_it(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = radar_entry(hass)
    fetch, evaluate = _radar(side_effect=MeteoSwissCommunicationError("timeout"))
    with fetch as fetched, evaluate as evaluated:
        await setup(hass, entry)
        assert entry.state is ConfigEntryState.LOADED
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "unavailable"
        fetched.side_effect, fetched.return_value = None, (SLOT, b"poh", b"meshs")
        evaluated.side_effect = MeteoSwissDecodeError("truncated")
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        evaluated.side_effect = None
        await refresh(hass, entry)
    assert state_of(hass, entry, "alarm", "binary_sensor").state == "on"


async def test_radar_without_data_in_the_radius_is_no_all_clear(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = radar_entry(hass)
    fetch, evaluate = _radar()
    with fetch, evaluate as evaluated:
        await setup(hass, entry)
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "on"
        evaluated.return_value = RadarEvaluation(None, None, None, 0, None, False)
        await refresh(hass, entry)
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "unknown"
        assert state_of(hass, entry, "status").state == "unknown"
        evaluated.return_value = CALM
        await refresh(hass, entry)
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "off"


async def test_entity_names_carry_the_device_name(hass: HomeAssistant, enable_custom_integrations) -> None:
    signal = vkf_entry(hass)
    radar = radar_entry(hass)
    fetch, evaluate = _radar()
    with patch(COORD + "async_poll_state", return_value=0), fetch, evaluate:
        await setup(hass, signal)  # sets up every entry of the integration
    assert state_of(hass, signal, "alarm", "binary_sensor").name == "Hail Protection VKF Hail Alarm"
    assert state_of(hass, signal, "status").name == "Hail Protection VKF Hail Warning Status"
    assert state_of(hass, radar, "alarm", "binary_sensor").name == "Hail Radar MeteoSwiss (Radius 10 km) Hail Alarm"
    assert state_of(hass, radar, "probability").name == "Hail Radar MeteoSwiss (Radius 10 km) Hail Probability"
    assert state_of(hass, radar, "hail_size").name == "Hail Radar MeteoSwiss (Radius 10 km) Hail Size"
    assert state_of(hass, radar, "radar_time").name == "Hail Radar MeteoSwiss (Radius 10 km) Radar Time"
    assert state_of(hass, radar, "status").entity_id == f"sensor.swiss_hail_protection_status_{radar.entry_id[-4:].lower()}"


# ----- names, ids and error messages from the translation files -----------------


async def test_entity_ids_and_unique_ids_stay_as_they_were(hass: HomeAssistant, enable_custom_integrations) -> None:
    signal = vkf_entry(hass)
    radar = radar_entry(hass)
    fetch, evaluate = _radar()
    with patch(COORD + "async_poll_state", return_value=0), fetch, evaluate:
        await setup(hass, signal)
    registry = er.async_get(hass)
    expected = {
        signal: [("binary_sensor", "alarm", "hail_alarm"), ("sensor", "status", "hail_status")],
        radar: [
            ("binary_sensor", "alarm", "hail_alarm"),
            ("sensor", "status", "hail_status"),
            ("sensor", "probability", "hail_probability"),
            ("sensor", "hail_size", "hail_size"),
            ("sensor", "radar_time", "radar_time"),
        ],
    }
    for entry, entities in expected.items():
        found = {item.entity_id: item for item in er.async_entries_for_config_entry(registry, entry.entry_id)}
        suffix = entry.entry_id[-4:].lower()
        assert sorted(found) == sorted(f"{domain}.swiss_hail_protection_{part}_{suffix}" for domain, part, _key in entities)
        for domain, part, key in entities:
            item = found[f"{domain}.swiss_hail_protection_{part}_{suffix}"]
            assert item.unique_id == f"{entry.entry_id}_{part}"
            assert item.translation_key == key
            assert item.has_entity_name is True
            assert item.disabled_by is None  # nothing is disabled by default
        device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
        assert device.identifiers == {(DOMAIN, entry.entry_id)}


async def test_entity_names_come_from_the_translations(hass: HomeAssistant, enable_custom_integrations) -> None:
    hass.config.language = "de"
    signal = vkf_entry(hass)
    radar = radar_entry(hass)
    fetch, evaluate = _radar()
    with patch(COORD + "async_poll_state", return_value=0), fetch, evaluate:
        await setup(hass, signal)
    assert state_of(hass, signal, "alarm", "binary_sensor").name == "Hagelschutz VKF Hagelalarm"
    assert state_of(hass, signal, "status").name == "Hagelschutz VKF Hagelwarnung Status"
    device = "Hagelradar MeteoSchweiz (Umkreis 10 km)"
    assert state_of(hass, radar, "alarm", "binary_sensor").name == f"{device} Hagelalarm"
    assert state_of(hass, radar, "status").name == f"{device} Hagelwarnung Status"
    assert state_of(hass, radar, "probability").name == f"{device} Hagelwahrscheinlichkeit"
    assert state_of(hass, radar, "hail_size").name == f"{device} Hagelkorngrösse"
    assert state_of(hass, radar, "radar_time").name == f"{device} Radarzeitpunkt"
    # the ids do not follow the language
    assert state_of(hass, radar, "probability").entity_id == f"sensor.swiss_hail_protection_probability_{radar.entry_id[-4:].lower()}"


def _translation(error) -> tuple:
    return error.translation_domain, error.translation_key, error.translation_placeholders


async def test_vkf_failures_carry_a_translated_message(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = vkf_entry(hass)
    with patch(COORD + "async_poll_state", return_value=0) as poll:
        await setup(hass, entry)
        poll.side_effect = HailApiTooManyPollsError("TooManyPollsException")
        await refresh(hass, entry)
        error = entry.runtime_data.last_exception
        assert _translation(error) == (DOMAIN, "vkf_quota_exhausted", None)
        assert str(error) == "VKF hail-warning service refused the poll: daily quota exhausted"  # the log line as before

        poll.side_effect = HailApiCommunicationError("timeout")
        await refresh(hass, entry)
        error = entry.runtime_data.last_exception
        assert _translation(error) == (DOMAIN, "vkf_unreachable", {"error": "timeout"})
        assert str(error) == "VKF hail-warning service unreachable: timeout"

        poll.side_effect = HailApiDeviceNotFoundError("DeviceNotFoundException")
        await refresh(hass, entry)
        error = entry.runtime_data.last_exception
        assert _translation(error) == (DOMAIN, "device_not_recognised", None)


async def test_radar_failures_carry_a_translated_message(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = radar_entry(hass)
    fetch, evaluate = _radar()
    with fetch as fetched, evaluate:
        await setup(hass, entry)
        fetched.side_effect = MeteoSwissNoDataError("gap")
        await refresh(hass, entry)
        error = entry.runtime_data.last_exception
        assert _translation(error) == (DOMAIN, "radar_no_products", {"minutes": "20"})
        assert str(error) == "MeteoSwiss hail radar data unavailable: gap"

        fetched.side_effect = MeteoSwissCommunicationError("HTTP 500")
        await refresh(hass, entry)
        error = entry.runtime_data.last_exception
        assert _translation(error) == (DOMAIN, "radar_unavailable", {"error": "HTTP 500"})
        assert str(error) == "MeteoSwiss hail radar data unavailable: HTTP 500"


async def test_unexpected_failure_at_radar_setup_is_retried(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = radar_entry(hass)
    fetch, evaluate = _radar(side_effect=RuntimeError("broken file"))
    with fetch, evaluate:
        await setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.reason == "broken file"
    assert entry.error_reason_translation_key == "first_refresh_failed"
    assert entry.error_reason_translation_placeholders == {"error": "broken file"}


def test_every_error_message_exists_in_all_languages() -> None:
    folder = Path(__file__).parent.parent / "custom_components" / DOMAIN
    used: set[str] = set()
    for name in ("__init__.py", "coordinator.py"):
        used |= set(re.findall(r'translation_key="([a-z_]+)"', (folder / name).read_text(encoding="utf-8")))
    assert len(used) == 6
    for path in (folder / "strings.json", *sorted((folder / "translations").glob("*.json"))):
        texts = json.loads(path.read_text(encoding="utf-8"))
        assert set(texts["exceptions"]) == used, path.name
        assert all(text["message"] for text in texts["exceptions"].values()), path.name


async def test_the_last_alarm_is_remembered_over_a_restart(hass: HomeAssistant, enable_custom_integrations, freezer) -> None:
    """Its beginning, and as its end the first reading without hail, also when that comes after a restart."""
    def times() -> tuple:
        attributes = state_of(hass, entry, "alarm", "binary_sensor").attributes
        return attributes["last_alarm"], attributes["last_alarm_ended"]

    entry = vkf_entry(hass)
    with patch(COORD + "async_poll_state", return_value=0) as poll:
        await setup(hass, entry)
        assert times() == (None, None)
        poll.return_value = 1
        freezer.tick(60)
        await refresh(hass, entry)
        began, ended = times()
        assert began is not None and ended is None
        poll.side_effect = TimeoutError()  # an outage is no all-clear, and a restart during it forgets nothing
        await refresh(hass, entry)
        assert await hass.config_entries.async_unload(entry.entry_id)
        poll.side_effect, poll.return_value = None, 0
        freezer.tick(3600)
        await setup(hass, entry)
        assert times()[0] == began and times()[1] > began
        ended = times()[1]
        freezer.tick(60)
        await refresh(hass, entry)
        assert times() == (began, ended)
        poll.return_value = 2
        await refresh(hass, entry)
        assert times()[0] > ended and times()[1] is None

