"""Two product files as MeteoSwiss published them (29 November 2026, 13:15
UTC, outside the hail season), decoded with the real HDF5 reader: the grid,
the nodata cells outside the radar range and an empty evaluation.

Source: MeteoSwiss, Open Government Data."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

from custom_components.swiss_hail_protection import meteoswiss
from custom_components.swiss_hail_protection.const import GRID_COLS, GRID_ROWS, STATUS_OFF_SEASON
from custom_components.swiss_hail_protection.coordinator import _status_for

pytest.importorskip("pyfive")

FIXTURES = Path(__file__).parent / "fixtures"
POH = (FIXTURES / "bzc263331315vl.845.h5").read_bytes()
MESHS = (FIXTURES / "mzc263331315vl.850.h5").read_bytes()
SLOT = datetime(2026, 11, 29, 13, 15, tzinfo=timezone.utc)


def test_file_names_match_the_slot() -> None:
    assert meteoswiss.slot_filename("bzc", "vl.845.h5", SLOT) == "bzc263331315vl.845.h5"
    assert meteoswiss.slot_filename("mzc", "vl.850.h5", SLOT) == "mzc263331315vl.850.h5"


@pytest.mark.parametrize("product", [POH, MESHS])
def test_grid_of_a_published_file(product: bytes) -> None:
    values = meteoswiss._decode(product)
    assert values.shape == (GRID_ROWS, GRID_COLS)
    assert np.isnan(values[0, 0])  # the corner lies outside the radar range
    assert np.isfinite(values).sum() > 300_000  # Switzerland and its surroundings carry data
    assert np.nanmax(values) == 0.0  # no hail in November


def test_evaluation_of_a_calm_winter_product() -> None:
    col, row = meteoswiss.grid_position(46.951, 7.439)  # Bern
    result = meteoswiss.evaluate(POH, MESHS, col, row, 10, 80)
    assert result == meteoswiss.RadarEvaluation(
        poh_home=0.0, poh_max=0.0, meshs_max=0.0, hail_cells=0, nearest_hail_km=None, home_covered=True
    )
    status = _status_for(result, SLOT, 80)
    assert (status.alarm, status.status) == (False, STATUS_OFF_SEASON)


def test_a_location_outside_the_radar_range_is_not_covered() -> None:
    result = meteoswiss.evaluate(POH, None, 5.5, 5.5, 10, 80)  # the north-western corner of the grid
    assert result.home_covered is False
    assert (result.poh_home, result.poh_max) == (None, None)


def test_a_truncated_file_is_a_decode_error() -> None:
    with pytest.raises(meteoswiss.MeteoSwissDecodeError):
        meteoswiss.evaluate(POH[:2000], None, 345.5, 280.5, 10, 80)
