"""Entries, radar results and small helpers shared by the tests."""
from __future__ import annotations

from datetime import datetime, timezone

from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.swiss_hail_protection.const import (
    CONF_DEVICE_ID,
    CONF_HWTYPE_ID,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_POH_THRESHOLD,
    CONF_RADIUS_KM,
    CONF_SOURCE,
    DOMAIN,
    SOURCE_METEOSWISS,
    SOURCE_VKF,
)
from custom_components.swiss_hail_protection.meteoswiss import RadarEvaluation

PACKAGE = "custom_components.swiss_hail_protection."
COORD = PACKAGE + "coordinator."

SERIAL = "A1B2C3D4E5F6"
VKF_DATA = {CONF_SOURCE: SOURCE_VKF, CONF_DEVICE_ID: SERIAL, CONF_HWTYPE_ID: 42}
BERN = {CONF_LATITUDE: 46.951, CONF_LONGITUDE: 7.439, CONF_RADIUS_KM: 10, CONF_POH_THRESHOLD: 80}
RADAR_DATA = {CONF_SOURCE: SOURCE_METEOSWISS, **BERN}
RADAR_UNIQUE_ID = "meteoswiss_46.951_7.439_10"

SLOT = datetime(2026, 7, 15, 14, 35, tzinfo=timezone.utc)
CALM = RadarEvaluation(poh_home=0.0, poh_max=0.0, meshs_max=None, hail_cells=0, nearest_hail_km=None, home_covered=True)
HAIL = RadarEvaluation(poh_home=35.0, poh_max=92.0, meshs_max=25.0, hail_cells=3, nearest_hail_km=4.2, home_covered=True)


def vkf_entry(hass: HomeAssistant, title: str = "VKF", **data) -> MockConfigEntry:
    values = {**VKF_DATA, **data}
    entry = MockConfigEntry(domain=DOMAIN, unique_id=values[CONF_DEVICE_ID], title=title, data=values)
    entry.add_to_hass(hass)
    return entry


def radar_entry(hass: HomeAssistant, unique_id: str = RADAR_UNIQUE_ID, **data) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=unique_id, title="Radar", data={**RADAR_DATA, **data})
    entry.add_to_hass(hass)
    return entry


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


def state_of(hass: HomeAssistant, entry: MockConfigEntry, part: str, domain: str = "sensor") -> State:
    """The state of one of the entry's entities, found by its unique id."""
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{entry.entry_id}_{part}")
    assert entity_id is not None, f"no {domain} entity for {part}"
    state = hass.states.get(entity_id)
    assert state is not None, f"{entity_id} has no state"
    return state
