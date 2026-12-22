"""Swiss Hail Protection integration."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.update_coordinator import UpdateFailed

from .const import CONF_DEVICE_ID, DOMAIN, SOURCE_VKF
from .coordinator import HailCoordinator, create_coordinator
from .device import entry_source, entry_title
from .frontend import async_serve_frontend
from .issues import async_clear_entry_issues

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["binary_sensor", "sensor"]

type HailConfigEntry = ConfigEntry[HailCoordinator]


def _not_ready(err: BaseException | None) -> ConfigEntryNotReady:
    """The failed first refresh as a retry: the plain text for the log, and the
    translated message of the failure itself where it carries one."""
    key = getattr(err, "translation_key", None)
    if key and getattr(err, "translation_domain", None) == DOMAIN:
        return ConfigEntryNotReady(
            str(err),
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders=getattr(err, "translation_placeholders", None),
        )
    return ConfigEntryNotReady(
        str(err),
        translation_domain=DOMAIN,
        translation_key="first_refresh_failed",
        translation_placeholders={"error": str(err)},
    )


async def async_setup_entry(hass: HomeAssistant, entry: HailConfigEntry) -> bool:
    # Before 1.1.2 the title of a VKF entry carried the device serial.
    serial = entry.data.get(CONF_DEVICE_ID)
    if entry_source(entry) == SOURCE_VKF and serial and serial in entry.title:
        hass.config_entries.async_update_entry(
            entry, title=entry_title(hass, SOURCE_VKF, entry.data)
        )

    coordinator = create_coordinator(hass, entry)
    # A source that does not deliver is not a reason to fail the setup: Home
    # Assistant would space its retries up to ten minutes apart, and a hail
    # warning must come back with the next regular poll. The entities stay
    # unavailable until then. Only an unexpected failure is retried the usual way.
    await coordinator.async_refresh()
    if not coordinator.last_update_success:
        error = coordinator.last_exception
        if not isinstance(error, UpdateFailed):
            raise _not_ready(error)
        _LOGGER.warning("%s: %s; the entities stay unavailable until the source delivers again", entry.title, error)

    entry.runtime_data = coordinator
    await async_serve_frontend(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: HailConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        async_clear_entry_issues(hass, entry.entry_id)
    return unloaded
