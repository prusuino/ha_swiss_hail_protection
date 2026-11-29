"""The diagnostics download: the facts of an entry without the serial, the
coordinates or the title, and long values cut to size."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from unittest.mock import patch

from homeassistant.core import HomeAssistant

from custom_components.swiss_hail_protection.api import HailApiCommunicationError
from custom_components.swiss_hail_protection.diagnostics import (
    MAX_ITEMS,
    MAX_TEXT,
    REDACTED,
    _compact,
    _entry_values,
    async_get_config_entry_diagnostics,
)

from .common import COORD, HAIL, SERIAL, SLOT, radar_entry, refresh, setup, vkf_entry


async def test_vkf_download_hides_the_serial(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = vkf_entry(hass, title=f"Signal {SERIAL}")
    with patch(COORD + "async_poll_state", return_value=2) as poll:
        await setup(hass, entry)
        result = await async_get_config_entry_diagnostics(hass, entry)
        assert SERIAL not in json.dumps(result, default=str)
        assert result["entry"]["title"] == REDACTED
        assert result["entry"]["unique_id"] == REDACTED
        assert result["entry"]["data"] == {"source": "vkf", "device_id": REDACTED, "hwtype_id": REDACTED}
        coordinator = result["coordinators"]["coordinator"]
        assert coordinator["last_update_success"] is True
        assert coordinator["last_exception"] is None
        assert coordinator["update_interval_seconds"] == 120
        assert (coordinator["data"]["alarm"], coordinator["data"]["status"], coordinator["data"]["state_code"]) == (True, "test_alarm", 2)
        assert {entity["state"] for entity in result["entities"]} == {"on", "test_alarm"}

        poll.side_effect = HailApiCommunicationError(f"https://example.invalid/{SERIAL}/poll")
        await refresh(hass, entry)
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["coordinators"]["coordinator"]["last_exception"] == "UpdateFailed"  # the type, never the text
    assert SERIAL not in json.dumps(result, default=str)


async def test_radar_download_hides_the_location(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = radar_entry(hass)
    with (
        patch(COORD + "async_fetch_latest_products", return_value=(SLOT, b"poh", b"meshs")),
        patch(COORD + "meteoswiss.evaluate", return_value=HAIL),
    ):
        await setup(hass, entry)
    result = await async_get_config_entry_diagnostics(hass, entry)
    dump = json.dumps(result, default=str)
    assert "46.951" not in dump and "7.439" not in dump
    assert result["entry"]["data"]["latitude"] == REDACTED
    assert result["entry"]["data"]["radius_km"] == 10
    assert result["coordinators"]["coordinator"]["data"]["radar_time"] == SLOT.isoformat()
    assert len(result["entities"]) == 5


async def test_entry_that_is_not_loaded(hass: HomeAssistant, enable_custom_integrations) -> None:
    result = await async_get_config_entry_diagnostics(hass, vkf_entry(hass))
    assert result["coordinators"] == {}
    assert result["entities"] == []


def test_long_values_are_cut_and_the_counts_kept() -> None:
    many = _compact(list(range(40)))
    assert len(many) == MAX_ITEMS + 1 and many[-1] == "… 15 more (40 total)"
    keys = _compact({f"k{n}": n for n in range(30)})
    assert len(keys) == MAX_ITEMS + 1 and keys["…"] == "5 more keys (30 total)"
    assert _compact("x" * 400) == "x" * MAX_TEXT + "…"
    assert _compact({"a", "a"}) == ["a"]

    deep: dict = {}
    level = deep
    for _ in range(12):
        level["next"] = {}
        level = level["next"]
    text = json.dumps(_compact(deep), ensure_ascii=False)
    assert text.count("next") == 9 and text.endswith('"…"' + "}" * 9)


def test_types_json_cannot_carry() -> None:
    @dataclass
    class Reading:
        latitude: float
        value: timedelta

    assert _compact(Reading(46.9, timedelta(minutes=2))) == {"latitude": REDACTED, "value": 120.0}
    assert _compact(date(2026, 7, 15)) == "2026-07-15"
    assert _compact(Reading) == str(Reading)  # a class, not a reading
    assert _compact({"Latitude": None, "lon": "", "ok": 1.5}) == {"Latitude": None, "lon": "", "ok": 1.5}  # nothing to hide in an empty value


def test_names_typed_by_the_user_are_hidden() -> None:
    assert _entry_values({"name": "Home", "location": "", "radius_km": 10}) == {"name": REDACTED, "location": "", "radius_km": 10}
