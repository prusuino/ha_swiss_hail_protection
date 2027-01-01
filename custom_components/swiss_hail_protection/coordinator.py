"""DataUpdateCoordinators for the two hail-signal sources."""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.data_entry_flow import UnknownFlow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import meteoswiss
from .api import (
    HailApiDeviceNotFoundError,
    HailApiError,
    HailApiTooManyPollsError,
    async_poll_state,
)
from .const import (
    CONF_DEVICE_ID,
    CONF_HWTYPE_ID,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_POH_THRESHOLD,
    CONF_RADIUS_KM,
    CONF_SOURCE,
    DOMAIN,
    METEOSWISS_MAX_SLOTS_BACK,
    METEOSWISS_MESHS_PREFIX,
    METEOSWISS_MESHS_RETRY_SECONDS,
    METEOSWISS_MESHS_SUFFIX,
    METEOSWISS_POH_PREFIX,
    METEOSWISS_POH_SUFFIX,
    METEOSWISS_PUBLISH_DELAY_SECONDS,
    METEOSWISS_SEASON_MONTHS,
    METEOSWISS_UPDATE_INTERVAL_SECONDS,
    OPT_METEOSWISS_MESHS_SUFFIX,
    OPT_METEOSWISS_POH_SUFFIX,
    SOURCE_METEOSWISS,
    SOURCE_VKF,
    STATE_CODE_NO_HAIL,
    STATE_CODE_TEST_ALARM,
    STATE_CODE_TO_STATUS,
    STATUS_HAIL,
    STATUS_NO_HAIL,
    STATUS_OFF_SEASON,
    VKF_NOT_RECOGNISED_GRACE_SECONDS,
    VKF_UPDATE_INTERVAL_SECONDS,
)

from .issues import IssueReporter

_LOGGER = logging.getLogger(__name__)


def entry_source(entry: ConfigEntry) -> str:
    """The entry's source; entries created before 1.1.0 are VKF entries."""
    result: str = entry.data.get(CONF_SOURCE, SOURCE_VKF)
    return result


@dataclass(frozen=True)
class HailData:
    """One successful refresh, as the entities read it.

    alarm / status / test_alarm are filled by both sources; the remaining
    fields belong to one source and stay None for the other.
    """

    alarm: bool | None  # the signal to act on: raise the blinds; None = no data
    status: str | None  # no_hail / hail / test_alarm / off_season, None = unknown
    test_alarm: bool = False
    # VKF
    state_code: int | None = None
    # MeteoSwiss
    radar_time: datetime | None = None
    poh_home: float | None = None
    poh_max: float | None = None
    meshs_max: float | None = None
    hail_cells: int | None = None
    nearest_hail_km: float | None = None


def parse_state_code(state_code: int) -> HailData:
    """Map a VKF currentState value to HailData.

    The specification encourages clients to treat the state as zero / non-zero
    and not to distinguish between the two hail cases, so an unknown non-zero
    code (a value a future API version might add) still raises the alarm;
    only the status sensor reports it as unknown.
    """
    return HailData(
        alarm=state_code != STATE_CODE_NO_HAIL,
        status=STATE_CODE_TO_STATUS.get(state_code),
        test_alarm=state_code == STATE_CODE_TEST_ALARM,
        state_code=state_code,
    )


class HailCoordinator(DataUpdateCoordinator[HailData]):
    """Common base: one coordinator per config entry."""

    source: str

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, interval: int) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{self.source}",
            config_entry=entry,
            update_interval=timedelta(seconds=interval),
        )
        self._entry = entry
        self.issues = IssueReporter(hass, entry.entry_id)


class VkfCoordinator(HailCoordinator):
    """Polls the VKF hail-warning state for one registered device."""

    source = SOURCE_VKF

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, entry, VKF_UPDATE_INTERVAL_SECONDS)
        self._unknown_code_logged = False
        # When the service began to deny each entry's device. Kept outside of
        # the coordinator, which is a new one after every reload.
        self._denied: dict[str, datetime] = hass.data.setdefault(f"{DOMAIN}_denied_since", {})

    @callback
    def _device_denied(self) -> None:
        """The service said "device not found".

        It also does that for a moment with a device it knows. So the polling
        goes on whatever happens (a hail signal must come back by itself), and
        the user is asked for a new serial only when the denial lasts.
        """
        now = dt_util.utcnow()
        since = self._denied.setdefault(self._entry.entry_id, now)
        self.issues.failure("not_recognised")
        if now - since >= timedelta(seconds=VKF_NOT_RECOGNISED_GRACE_SECONDS):
            self._entry.async_start_reauth(self.hass)

    @callback
    def _device_accepted(self) -> None:
        """The serial is right after all: withdraw the question for a new one."""
        self.issues.clear("not_recognised")
        if self._denied.pop(self._entry.entry_id, None) is None:
            return
        for flow in list(self._entry.async_get_active_flows(self.hass, {SOURCE_REAUTH})):
            try:
                self.hass.config_entries.flow.async_abort(flow["flow_id"])
            except UnknownFlow:  # just finished by the user
                pass

    async def _async_update_data(self) -> HailData:
        data = self._entry.data
        try:
            state_code = await async_poll_state(
                async_get_clientsession(self.hass),
                data[CONF_DEVICE_ID],
                int(data[CONF_HWTYPE_ID]),
            )
        except HailApiDeviceNotFoundError as err:
            # Not ConfigEntryAuthFailed: that would end the polling for good.
            self._device_denied()
            raise UpdateFailed(
                "The VKF service does not recognise the configured device serial",
                translation_domain=DOMAIN,
                translation_key="device_not_recognised",
            ) from err
        except HailApiTooManyPollsError as err:
            self.issues.failure("unreachable", {"host": "meteo.netitservices.com"})
            raise UpdateFailed(
                "VKF hail-warning service refused the poll: daily quota exhausted",
                translation_domain=DOMAIN,
                translation_key="vkf_quota_exhausted",
            ) from err
        except HailApiError as err:
            self.issues.failure("unreachable", {"host": "meteo.netitservices.com"})
            raise UpdateFailed(
                f"VKF hail-warning service unreachable: {err}",
                translation_domain=DOMAIN,
                translation_key="vkf_unreachable",
                translation_placeholders={"error": str(err)},
            ) from err
        self.issues.clear("unreachable")
        self._device_accepted()

        if state_code not in STATE_CODE_TO_STATUS and not self._unknown_code_logged:
            self._unknown_code_logged = True
            _LOGGER.warning(
                "VKF hail-warning service returned the undocumented state %s; "
                "treating it as an active warning",
                state_code,
            )
        return parse_state_code(state_code)


async def async_fetch_latest_products(
    hass: HomeAssistant,
    suffixes: list[str],
    skip_slot: datetime | None = None,
) -> tuple[datetime, bytes | None, bytes | None]:
    """Newest available POH and MESHS files among the recent five-minute slots.

    Returns (slot, poh_bytes, meshs_bytes). poh_bytes is None only when the
    newest available slot equals skip_slot (nothing new to download). If no
    slot in the window has a POH file, the current suffixes are re-discovered
    from the day's STAC item and the window is tried once more with them
    (suffixes is updated in place); then MeteoSwissNoDataError.
    """
    session = async_get_clientsession(hass)
    newest = meteoswiss.latest_slot(
        dt_util.utcnow(), timedelta(seconds=METEOSWISS_PUBLISH_DELAY_SECONDS)
    )
    slots = [newest - timedelta(minutes=5 * i) for i in range(METEOSWISS_MAX_SLOTS_BACK)]

    for attempt in range(2):
        poh_suffix, meshs_suffix = suffixes
        for slot in slots:
            if skip_slot is not None and slot == skip_slot:
                return slot, None, None
            poh = await meteoswiss.async_download(
                session, meteoswiss.slot_url(METEOSWISS_POH_PREFIX, poh_suffix, slot)
            )
            if poh is None:
                continue
            meshs = await meteoswiss.async_download(
                session, meteoswiss.slot_url(METEOSWISS_MESHS_PREFIX, meshs_suffix, slot)
            )
            return slot, poh, meshs
        if attempt == 0:
            discovered = await meteoswiss.async_discover_suffixes(session, newest)
            if discovered == (None, None) or list(discovered) == suffixes:
                break
            suffixes[0] = discovered[0] or suffixes[0]
            suffixes[1] = discovered[1] or suffixes[1]
            _LOGGER.info("MeteoSwiss product file names changed; using suffixes %s", suffixes)
    raise meteoswiss.MeteoSwissNoDataError(
        f"no hail product published for the last {METEOSWISS_MAX_SLOTS_BACK} slots"
    )


def _status_for(evaluation: meteoswiss.RadarEvaluation, slot: datetime, threshold: float) -> HailData:
    # Without any data within the radius nobody knows whether it hails: neither
    # an alarm nor the all-clear.
    alarm = None if evaluation.poh_max is None else evaluation.poh_max >= threshold
    if evaluation.poh_max is None:
        status = None  # no data within the radius
    elif alarm:
        status = STATUS_HAIL
    elif slot.month not in METEOSWISS_SEASON_MONTHS and not evaluation.poh_max:
        # Outside April..September the products are published but empty.
        status = STATUS_OFF_SEASON
    else:
        status = STATUS_NO_HAIL
    return HailData(
        alarm=alarm,
        status=status,
        radar_time=slot,
        poh_home=evaluation.poh_home,
        poh_max=evaluation.poh_max,
        meshs_max=evaluation.meshs_max,
        hail_cells=evaluation.hail_cells,
        nearest_hail_km=evaluation.nearest_hail_km,
    )


class MeteoSwissCoordinator(HailCoordinator):
    """Downloads the newest hail radar products and evaluates them around the location."""

    source = SOURCE_METEOSWISS

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, entry, METEOSWISS_UPDATE_INTERVAL_SECONDS)
        # Start with the suffixes that worked last time (entry options), else the built-in ones.
        self._suffixes = [
            entry.options.get(OPT_METEOSWISS_POH_SUFFIX) or METEOSWISS_POH_SUFFIX,
            entry.options.get(OPT_METEOSWISS_MESHS_SUFFIX) or METEOSWISS_MESHS_SUFFIX,
        ]
        self._last_slot: datetime | None = None
        self._cancel_meshs_retry: CALLBACK_TYPE | None = None

    @callback
    def _drop_meshs_retry(self) -> None:
        if self._cancel_meshs_retry is not None:
            self._cancel_meshs_retry()
            self._cancel_meshs_retry = None

    @callback
    def _plan_meshs_retry(self, slot: datetime, poh: bytes) -> None:
        """The slot's hail-size file was not out yet: ask for it once more, a little later.

        The alarm does not wait for it: it is already shown from the
        probability file alone.
        """

        @callback
        def _due(_now: datetime) -> None:
            self._cancel_meshs_retry = None
            self._entry.async_create_background_task(
                self.hass,
                self._async_add_hail_size(slot, poh),
                name=f"{DOMAIN} late hail size",
            )

        self._drop_meshs_retry()
        self._cancel_meshs_retry = async_call_later(
            self.hass, METEOSWISS_MESHS_RETRY_SECONDS, _due
        )

    async def _async_add_hail_size(self, slot: datetime, poh: bytes) -> None:
        """Read the hail-size file that was late and add its figure to the slot shown."""
        data = self._entry.data
        try:
            meshs = await meteoswiss.async_download(
                async_get_clientsession(self.hass),
                meteoswiss.slot_url(METEOSWISS_MESHS_PREFIX, self._suffixes[1], slot),
            )
            if meshs is None:
                return  # still not there: the next slot brings its own
            col, row = meteoswiss.grid_position(data[CONF_LATITUDE], data[CONF_LONGITUDE])
            evaluation = await self.hass.async_add_executor_job(
                meteoswiss.evaluate,
                poh,
                meshs,
                col,
                row,
                float(data[CONF_RADIUS_KM]),
                float(data[CONF_POH_THRESHOLD]),
            )
        except meteoswiss.MeteoSwissError as err:
            _LOGGER.debug("Late hail-size file of %s not read: %s", slot, err)
            return
        shown = self.data
        if shown is None or shown.radar_time != slot or self._last_slot != slot:
            return  # a newer slot is shown by now
        if not self.last_update_success or evaluation.meshs_max == shown.meshs_max:
            return
        # Only the hail size is added: everything else stays as it was evaluated.
        self.data = replace(shown, meshs_max=evaluation.meshs_max)
        self.async_update_listeners()

    async def async_shutdown(self) -> None:
        self._drop_meshs_retry()
        await super().async_shutdown()

    def _remember_suffixes(self) -> None:
        """Keep the suffixes that just worked in the entry options for the next start."""
        options = self._entry.options
        if [
            options.get(OPT_METEOSWISS_POH_SUFFIX),
            options.get(OPT_METEOSWISS_MESHS_SUFFIX),
        ] == self._suffixes:
            return
        self.hass.config_entries.async_update_entry(
            self._entry,
            options={
                **options,
                OPT_METEOSWISS_POH_SUFFIX: self._suffixes[0],
                OPT_METEOSWISS_MESHS_SUFFIX: self._suffixes[1],
            },
        )

    async def _async_update_data(self) -> HailData:
        data = self._entry.data
        self._drop_meshs_retry()
        try:
            slot, poh, meshs = await async_fetch_latest_products(
                self.hass, self._suffixes, skip_slot=self._last_slot
            )
            if poh is None:
                # Nothing newer than what the entities already show.
                self.issues.clear("unreachable")
                self.issues.clear("no_products")
                return self.data
            col, row = meteoswiss.grid_position(data[CONF_LATITUDE], data[CONF_LONGITUDE])
            evaluation = await self.hass.async_add_executor_job(
                meteoswiss.evaluate,
                poh,
                meshs,
                col,
                row,
                float(data[CONF_RADIUS_KM]),
                float(data[CONF_POH_THRESHOLD]),
            )
        except meteoswiss.MeteoSwissNoDataError as err:
            # Publication gaps happen; a notice only after about an hour of them.
            self.issues.clear("unreachable")
            self.issues.failure("no_products", {"host": "data.geo.admin.ch"}, after=12)
            raise UpdateFailed(
                f"MeteoSwiss hail radar data unavailable: {err}",
                translation_domain=DOMAIN,
                translation_key="radar_no_products",
                translation_placeholders={"minutes": str(5 * METEOSWISS_MAX_SLOTS_BACK)},
            ) from err
        except meteoswiss.MeteoSwissError as err:
            self.issues.failure("unreachable", {"host": "data.geo.admin.ch"})
            raise UpdateFailed(
                f"MeteoSwiss hail radar data unavailable: {err}",
                translation_domain=DOMAIN,
                translation_key="radar_unavailable",
                translation_placeholders={"error": str(err)},
            ) from err
        self.issues.clear("unreachable")
        self.issues.clear("no_products")

        self._last_slot = slot
        self._remember_suffixes()
        if meshs is None:
            self._plan_meshs_retry(slot, poh)
        return _status_for(evaluation, slot, float(data[CONF_POH_THRESHOLD]))


def create_coordinator(hass: HomeAssistant, entry: ConfigEntry) -> HailCoordinator:
    if entry_source(entry) == SOURCE_METEOSWISS:
        return MeteoSwissCoordinator(hass, entry)
    return VkfCoordinator(hass, entry)
