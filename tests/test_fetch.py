"""Which five-minute slot is used: the newest that exists, an older one
during a delay, nothing when the newest is already shown, and the second
attempt after MeteoSwiss renamed the files."""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.swiss_hail_protection.coordinator import async_fetch_latest_products
from custom_components.swiss_hail_protection.meteoswiss import MeteoSwissNoDataError

from .common import PACKAGE

NOW = "2026-07-15 14:38:20+00:00"
SLOT_35 = datetime(2026, 7, 15, 14, 35, tzinfo=timezone.utc)
SLOT_30 = datetime(2026, 7, 15, 14, 30, tzinfo=timezone.utc)
OLD = ["rl.845.h5", "rl.850.h5"]


def _files(*available: str):
    """A download that knows only URLs containing one of the given parts."""

    async def download(_session, url: str) -> bytes | None:
        if any(part in url for part in available):
            return b"poh" if "/bzc" in url else b"meshs"
        return None

    return patch(PACKAGE + "meteoswiss.async_download", side_effect=download)


def _catalog(result):
    return patch(PACKAGE + "meteoswiss.async_discover_suffixes", AsyncMock(return_value=result))


async def test_newest_slot(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(NOW)
    with _files("1435") as download:
        assert await async_fetch_latest_products(hass, list(OLD)) == (SLOT_35, b"poh", b"meshs")
    assert download.call_count == 2


async def test_older_slot_while_the_newest_is_late(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(NOW)
    with _files("bzc261961430"):  # the POH file of 14:30, no MESHS file
        assert await async_fetch_latest_products(hass, list(OLD)) == (SLOT_30, b"poh", None)


async def test_nothing_newer_than_what_is_shown(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(NOW)
    with _files("1435") as download:
        assert await async_fetch_latest_products(hass, list(OLD), skip_slot=SLOT_35) == (SLOT_35, None, None)
    download.assert_not_called()
    with _files("1430") as download:
        assert await async_fetch_latest_products(hass, list(OLD), skip_slot=SLOT_30) == (SLOT_30, None, None)
    assert download.call_count == 1  # only the missing 14:35 file was asked for


async def test_publication_gap(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(NOW)
    with _files() as download, _catalog((None, None)), pytest.raises(MeteoSwissNoDataError, match="last 4 slots"):
        await async_fetch_latest_products(hass, list(OLD))
    assert download.call_count == 4
    # the catalog lists the names we already tried: no second round
    with _files() as download, _catalog(tuple(OLD)), pytest.raises(MeteoSwissNoDataError):
        await async_fetch_latest_products(hass, list(OLD))
    assert download.call_count == 4


async def test_renamed_files_are_found_and_remembered(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(NOW)
    suffixes = list(OLD)
    with _files("rl.900.h5", "rl.901.h5"), _catalog(("rl.900.h5", "rl.901.h5")) as catalog:
        assert await async_fetch_latest_products(hass, suffixes) == (SLOT_35, b"poh", b"meshs")
    assert suffixes == ["rl.900.h5", "rl.901.h5"]
    catalog.assert_awaited_once()
    # only the POH name changed: the MESHS name stays
    suffixes = list(OLD)
    with _files("rl.900.h5", "rl.850.h5"), _catalog(("rl.900.h5", None)):
        assert await async_fetch_latest_products(hass, suffixes) == (SLOT_35, b"poh", b"meshs")
    assert suffixes == ["rl.900.h5", "rl.850.h5"]


async def test_new_names_without_files_end_as_a_gap(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(NOW)
    with _files() as download, _catalog(("rl.900.h5", "rl.901.h5")), pytest.raises(MeteoSwissNoDataError):
        await async_fetch_latest_products(hass, list(OLD))
    assert download.call_count == 8  # both rounds over the four slots
