"""Whole entries from setup to unload: what the entities show for the VKF
signal and for the radar, what happens while a source is silent, and what a
failed setup leads to."""
from __future__ import annotations

import logging
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir

from custom_components.swiss_hail_protection.api import (
    HailApiCommunicationError,
    HailApiDeviceNotFoundError,
    HailApiTooManyPollsError,
)
from custom_components.swiss_hail_protection.const import (
    DOMAIN,
    OPT_METEOSWISS_MESHS_SUFFIX,
    OPT_METEOSWISS_POH_SUFFIX,
    VERSION,
)
from custom_components.swiss_hail_protection.meteoswiss import (
    MeteoSwissCommunicationError,
    MeteoSwissNoDataError,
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


async def test_vkf_unknown_serial_asks_for_a_new_one(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = vkf_entry(hass)
    with patch(COORD + "async_poll_state", side_effect=HailApiDeviceNotFoundError("DeviceNotFoundException")):
        await setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_vkf_service_down_at_setup_is_retried(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = vkf_entry(hass)
    with patch(COORD + "async_poll_state", side_effect=HailApiCommunicationError("timeout")):
        await setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY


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
        assert "published no hail product" in caplog.text
        assert state_of(hass, entry, "alarm", "binary_sensor").state == "unavailable"
        assert state_of(hass, entry, "radar_time").state == "unavailable"  # there never was a product

        fetched.side_effect = None
        fetched.return_value = (SLOT, b"poh", b"meshs")
        await refresh(hass, entry)
    assert state_of(hass, entry, "alarm", "binary_sensor").state == "on"
    assert state_of(hass, entry, "radar_time").state == SLOT.isoformat()


async def test_radar_service_down_at_setup_is_retried(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = radar_entry(hass)
    fetch, evaluate = _radar(side_effect=MeteoSwissCommunicationError("timeout"))
    with fetch, evaluate:
        await setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY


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
