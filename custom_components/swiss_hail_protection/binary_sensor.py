"""Alarm binary sensor: on while the configured source signals hail."""
from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoredExtraData, RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import CONF_POH_THRESHOLD, CONF_RADIUS_KM, DOMAIN, SOURCE_METEOSWISS
from .coordinator import HailCoordinator
from .device import attribution, device_info, entry_source, entry_suffix

# Read-only entities fed by one coordinator: nothing to limit.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: HailCoordinator = entry.runtime_data
    async_add_entities([HailAlarmBinarySensor(hass, coordinator, entry)])


class HailAlarmBinarySensor(CoordinatorEntity[HailCoordinator], RestoreEntity, BinarySensorEntity):
    """The signal a blind controller acts on: on = raise the blinds.

    Identical for both sources, so an automation does not care where the
    signal comes from. For the VKF signal it follows the specification's
    advice to treat the state as zero / non-zero, so a test alarm switches
    it on exactly like real hail — that is what the VKF function test
    expects of the building. For the MeteoSwiss radar it is on while the
    probability of hail within the radius reaches the configured threshold.

    When the last alarm began and ended is remembered over a restart, so an
    automation can tell that an alarm ended while Home Assistant was down:
    the end is then the moment the source was first read again.
    """

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.SAFETY
    _attr_translation_key = "hail_alarm"

    def __init__(
        self, hass: HomeAssistant, coordinator: HailCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_alarm"
        self._attr_device_info = device_info(hass, entry)
        self._attr_attribution = attribution(entry)
        # Suggested id only (see entry_suffix): existing entities keep theirs.
        self.entity_id = f"binary_sensor.{DOMAIN}_alarm_{entry_suffix(entry)}"
        self._alarm_began: str | None = None
        self._alarm_ended: str | None = None  # None while an alarm is on

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        """Kept apart from the attributes, which are gone while the source is down."""
        return RestoredExtraData({"began": self._alarm_began, "ended": self._alarm_ended})

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (stored := await self.async_get_last_extra_data()) is not None:
            kept = stored.as_dict()
            self._alarm_began, self._alarm_ended = kept.get("began"), kept.get("ended")
        self._follow()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._follow()
        super()._handle_coordinator_update()

    def _follow(self) -> None:
        """Note when an alarm begins or ends. A failed read says neither."""
        if not self.coordinator.last_update_success or (on := self.is_on) is None:
            return
        running = self._alarm_began is not None and self._alarm_ended is None
        if on and not running:
            self._alarm_began, self._alarm_ended = dt_util.utcnow().isoformat(), None
        elif not on and running:
            self._alarm_ended = dt_util.utcnow().isoformat()

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        return data.alarm if data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        if not data:
            return {}
        times = {"last_alarm": self._alarm_began, "last_alarm_ended": self._alarm_ended}
        if entry_source(self._entry) == SOURCE_METEOSWISS:
            return {
                "source": SOURCE_METEOSWISS,
                "radar_time": data.radar_time,
                "poh_max": data.poh_max,
                "poh_home": data.poh_home,
                "meshs_max": data.meshs_max,
                "hail_cells": data.hail_cells,
                "nearest_hail_km": data.nearest_hail_km,
                "radius_km": self._entry.data.get(CONF_RADIUS_KM),
                "poh_threshold": self._entry.data.get(CONF_POH_THRESHOLD),
                **times,
            }
        return {
            "source": entry_source(self._entry),
            "state_code": data.state_code,
            "test_alarm": data.test_alarm,
            **times,
        }
