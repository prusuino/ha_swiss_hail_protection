"""MeteoSwiss products: the download, the search for renamed files and the
evaluation around a location. The HDF5 reader is replaced by a stand-in that
hands out prepared grids, so the arithmetic runs on real arrays."""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import aiohttp
import numpy as np
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.swiss_hail_protection import meteoswiss
from custom_components.swiss_hail_protection.const import GRID_COLS, GRID_ROWS, METEOSWISS_STAC_ITEMS_URL
from custom_components.swiss_hail_protection.meteoswiss import (
    MeteoSwissCommunicationError,
    MeteoSwissDecodeError,
)

URL = meteoswiss.slot_url("bzc", "rl.845.h5", datetime(2026, 7, 15, 14, 35, tzinfo=timezone.utc))
TODAY = f"{METEOSWISS_STAC_ITEMS_URL}/20260715-ch"
YESTERDAY = f"{METEOSWISS_STAC_ITEMS_URL}/20260714-ch"
DAY = datetime(2026, 7, 15, 0, 2, tzinfo=timezone.utc)


# ----- download ---------------------------------------------------------------


async def test_download_returns_the_file(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(URL, content=b"\x89HDF")
    assert await meteoswiss.async_download(async_get_clientsession(hass), URL) == b"\x89HDF"


@pytest.mark.parametrize("status", [403, 404])
async def test_missing_file_is_not_an_error(hass: HomeAssistant, aioclient_mock, status: int) -> None:
    aioclient_mock.get(URL, status=status)
    assert await meteoswiss.async_download(async_get_clientsession(hass), URL) is None


async def test_download_errors(hass: HomeAssistant, aioclient_mock) -> None:
    session = async_get_clientsession(hass)
    aioclient_mock.get(URL, status=500)
    with pytest.raises(MeteoSwissCommunicationError, match="HTTP 500"):
        await meteoswiss.async_download(session, URL)
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, exc=TimeoutError())
    with pytest.raises(MeteoSwissCommunicationError, match="timeout"):
        await meteoswiss.async_download(session, URL)
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, exc=aiohttp.ClientConnectionError("down"))
    with pytest.raises(MeteoSwissCommunicationError, match="ClientConnectionError"):
        await meteoswiss.async_download(session, URL)


# ----- renamed product files ----------------------------------------------------

ASSETS = {
    "assets": {
        "bzc261952350rl.900.h5": {},
        "bzc261952355rl.900.h5": {},
        "mzc261952355rl.901.h5": {},
        "bzc.txt": {},  # too short to be a product file
        "cpc261952355rl.001.h5": {},
    }
}


async def test_suffixes_come_from_the_day_item(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(TODAY, json=ASSETS)
    assert await meteoswiss.async_discover_suffixes(async_get_clientsession(hass), DAY) == ("rl.900.h5", "rl.901.h5")


async def test_right_after_midnight_the_previous_day_is_asked(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(TODAY, status=404)
    aioclient_mock.get(YESTERDAY, json={"assets": {"bzc261952355rl.900.h5": {}}})
    assert await meteoswiss.async_discover_suffixes(async_get_clientsession(hass), DAY) == ("rl.900.h5", None)


async def test_no_day_item_and_an_item_without_assets(hass: HomeAssistant, aioclient_mock) -> None:
    session = async_get_clientsession(hass)
    aioclient_mock.get(TODAY, status=404)
    aioclient_mock.get(YESTERDAY, status=404)
    assert await meteoswiss.async_discover_suffixes(session, DAY) == (None, None)
    aioclient_mock.clear_requests()
    aioclient_mock.get(TODAY, json={"id": "20260715-ch"})
    assert await meteoswiss.async_discover_suffixes(session, DAY) == (None, None)


async def test_catalog_errors(hass: HomeAssistant, aioclient_mock) -> None:
    session = async_get_clientsession(hass)
    aioclient_mock.get(TODAY, status=502)
    with pytest.raises(MeteoSwissCommunicationError, match="HTTP 502"):
        await meteoswiss.async_discover_suffixes(session, DAY)
    aioclient_mock.clear_requests()
    aioclient_mock.get(TODAY, exc=TimeoutError())
    with pytest.raises(MeteoSwissCommunicationError, match="timeout"):
        await meteoswiss.async_discover_suffixes(session, DAY)
    aioclient_mock.clear_requests()
    aioclient_mock.get(TODAY, text="<html>busy</html>")
    with pytest.raises(MeteoSwissCommunicationError, match="JSONDecodeError"):
        await meteoswiss.async_discover_suffixes(session, DAY)


@pytest.mark.parametrize(
    "answer",
    [
        ["bzc261952355rl.900.h5"],  # a list where the item should be
        "busy",
        42,
        {"assets": "bzc261952355rl.900.h5"},
        {"assets": 7},
    ],
)
async def test_a_catalog_answer_that_is_no_day_item(hass: HomeAssistant, aioclient_mock, answer) -> None:
    aioclient_mock.get(TODAY, json=answer)
    with pytest.raises(MeteoSwissCommunicationError, match="unexpected catalog answer"):
        await meteoswiss.async_discover_suffixes(async_get_clientsession(hass), DAY)


async def test_asset_names_that_are_no_text_are_passed_over(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(TODAY, json={"assets": [7, None, "bzc261952355rl.900.h5"]})
    assert await meteoswiss.async_discover_suffixes(async_get_clientsession(hass), DAY) == ("rl.900.h5", None)


# ----- decoding and evaluation --------------------------------------------------

PRODUCTS: dict[bytes, tuple[np.ndarray, dict]] = {}


class _FakeH5File:
    """Stands in for pyfive.File: hands out the grid registered under the file's bytes."""

    def __init__(self, stream) -> None:
        self._grid, self._what = PRODUCTS[stream.read()]

    def __getitem__(self, path: str):
        if path == "/dataset1/data1/data":
            return self._grid
        if path == "/dataset1/data1/what":
            return SimpleNamespace(attrs=self._what)
        raise KeyError(path)


@pytest.fixture(autouse=True)
def fake_pyfive(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyfive", SimpleNamespace(File=_FakeH5File))
    PRODUCTS.clear()
    yield
    PRODUCTS.clear()


def _product(name: bytes, cells: dict[tuple[int, int], float], *, fill: float = 0.0, **what) -> bytes:
    grid = np.full((GRID_ROWS, GRID_COLS), fill, dtype=float)
    for (row, col), value in cells.items():
        grid[row, col] = value
    PRODUCTS[name] = (grid, what)
    return name


BERN_COL, BERN_ROW = 345.5, 280.5  # the centre of cell (280, 345)
HAIL_CELLS = {(280, 350): 0.9, (280, 351): 0.95, (281, 350): 0.85, (280, 400): 0.99}


def test_hail_near_the_location() -> None:
    poh = _product(b"poh", HAIL_CELLS | {(280, 345): 0.35}, gain=1.0, offset=0.0, nodata=255.0, quantity=b"POH")
    meshs = _product(b"meshs", {(280, 350): 50.0, (280, 400): 120.0}, gain=0.5, offset=0.0, quantity="MESHS")
    result = meteoswiss.evaluate(poh, meshs, BERN_COL, BERN_ROW, 10, 80)
    assert result.home_covered is True
    assert result.poh_home == pytest.approx(35.0)  # the files store a fraction, the sensor shows percent
    assert result.poh_max == pytest.approx(95.0)  # the cell 55 km away does not count
    assert result.hail_cells == 3
    assert result.nearest_hail_km == 5.0
    assert result.meshs_max == pytest.approx(25.0)  # gain applied, the far cell left out


def test_a_wider_radius_sees_the_far_cell() -> None:
    poh = _product(b"poh", HAIL_CELLS, quantity=b"POH")
    result = meteoswiss.evaluate(poh, None, BERN_COL, BERN_ROW, 60, 80)
    assert result.poh_max == pytest.approx(99.0)
    assert result.hail_cells == 4
    assert result.meshs_max is None  # no MESHS file for this slot


def test_percent_values_are_left_alone_and_the_threshold_itself_counts() -> None:
    poh = _product(b"poh", {(280, 346): 80.0, (280, 347): 79.0}, quantity="POH")
    result = meteoswiss.evaluate(poh, None, BERN_COL, BERN_ROW, 10, 80)
    assert result.poh_max == 80.0
    assert result.hail_cells == 1
    assert result.nearest_hail_km == 1.0


def test_calm_weather() -> None:
    poh = _product(b"poh", {}, quantity=b"POH", nodata=float("nan"))
    result = meteoswiss.evaluate(poh, None, BERN_COL, BERN_ROW, 10, 80)
    assert (result.poh_home, result.poh_max, result.hail_cells, result.nearest_hail_km) == (0.0, 0.0, 0, None)


def test_location_without_radar_data() -> None:
    # the whole product is nodata: nothing known around the location
    poh = _product(b"poh", {}, fill=255.0, nodata=255.0, quantity=b"POH")
    result = meteoswiss.evaluate(poh, None, BERN_COL, BERN_ROW, 10, 80)
    assert result.home_covered is False
    assert (result.poh_home, result.poh_max, result.hail_cells) == (None, None, 0)
    # outside the grid altogether
    calm = _product(b"calm", {}, quantity=b"POH")
    assert meteoswiss.evaluate(calm, None, -20.0, BERN_ROW, 10, 80).home_covered is False


def test_files_that_are_not_the_expected_product() -> None:
    with pytest.raises(MeteoSwissDecodeError, match="KeyError"):
        meteoswiss.evaluate(b"unknown bytes", None, BERN_COL, BERN_ROW, 10, 80)
    PRODUCTS[b"small"] = (np.zeros((10, 10)), {})
    with pytest.raises(MeteoSwissDecodeError, match="unexpected grid"):
        meteoswiss.evaluate(b"small", None, BERN_COL, BERN_ROW, 10, 80)
