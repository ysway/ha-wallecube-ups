"""Fetch and normalize a single UPS snapshot for both entity platforms."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from math import isfinite
from time import monotonic
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import WaliAuthError, WaliClient, WaliError, WaliRateLimit
from .ble import async_read_ble
from .const import (
    DEFAULT_API_URL,
    DOMAIN,
    LEGACY_SCAN_INTERVAL,
    TELEMETRY_MAX_AGE,
    WALI_URL,
)
from .local import AUTO_USB_PORT, PORT_PATTERN, LocalError, async_read_local
from .nut import async_read_nut

_LOGGER = logging.getLogger(__name__)

CELL_FIELDS = tuple(f"batteryVoltage_{index}" for index in range(1, 5))
NUMERIC_FIELDS = (
    "voltageInput",
    "currentInput",
    "voltageOut",
    "currentOut",
    "pwrOut",
    "batteryCapacity",
    "batteryVoltage",
    "batteryHealth",
    "bt",
    "batteryCycles",
    "chargingCurrent",
    "leftSecs",
    "totalConsumption",
    *CELL_FIELDS,
)
FLAG_FIELDS = ("charging", "discharging", "acOk", "overLoad")
DEVICE_FIELDS = (
    "nickname",
    "model",
    "realModel",
    "status",
    "statusEx",
    "ipAddr",
    "macAddr",
    "sysSwVer",
    "sysHwVer",
    "upsSwVer",
    "upsHwVer",
)


def number(value: Any) -> int | float | None:
    """Return a finite measurement and preserve zero."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    return value if isinstance(value, float) and isfinite(value) else None


def flag(value: Any) -> bool | None:
    """Preserve unknown flags and accept the equivalent JSON integers."""
    if value in (True, False):
        return bool(value)
    return None


def report_time(value: Any) -> datetime | None:
    """Convert the API's Unix seconds into an aware timestamp."""
    timestamp = number(value)
    if timestamp is None or timestamp <= 0:
        return None
    try:
        return datetime.fromtimestamp(timestamp, UTC)
    except (OverflowError, OSError, ValueError):
        return None


def balance_spread(
    balance: dict[str, Any], cells: tuple[int | float | None, ...]
) -> int | float | None:
    """Convert the cloud's voltage spread to millivolts, or use four cells."""
    value = balance.get("voltageDiff")
    if isinstance(value, str):
        amount, _, unit = value.strip().lower().partition(" ")
        # The captured value is formatted as "22 mV".
        if unit.strip() in ("mv", "v"):
            measurement = number(amount)
            if measurement is not None and measurement >= 0:
                return measurement * (1000 if unit.strip() == "v" else 1)
    known_cells = [cell for cell in cells if cell is not None and cell > 0]
    if len(known_cells) == len(CELL_FIELDS):
        return round((max(known_cells) - min(known_cells)) * 1000, 3)
    return None


@dataclass(frozen=True)
class WaliSnapshot:
    """The fields used by entities and the freshness of the cloud report."""

    device: dict[str, Any]
    log: dict[str, Any]
    last_report: datetime | None
    stale: bool | None
    source: str = "cloud"
    local_fields: frozenset[str] = frozenset()
    field_sources: dict[str, str] = field(default_factory=dict)
    usb_port: str | None = None

    @property
    def cloud_connected(self) -> bool | None:
        """Recognize the observed online code and explicit offline labels."""
        label = str(self.device.get("statusEx") or "").strip().casefold()
        if label in {"离线", "離線", "offline"}:
            return False
        if self.device.get("status") in (2, "2") or label in {"在线", "在線", "online"}:
            return True
        return None

    @property
    def telemetry_available(self) -> bool:
        return bool(self.log) and self.stale is not True

    @classmethod
    def from_device(cls, device: dict[str, Any], now: datetime) -> "WaliSnapshot":
        """Keep usable values without inventing telemetry for missing ones."""
        metadata = {key: device.get(key) for key in DEVICE_FIELDS}
        source = device.get("log")
        if not isinstance(source, dict) or not source:
            return cls(metadata, {}, None, True)

        last_report = report_time(source.get("ts"))
        stale = (
            None
            if last_report is None
            else now - last_report > timedelta(seconds=TELEMETRY_MAX_AGE)
        )
        log = {key: number(source[key]) for key in NUMERIC_FIELDS if key in source}
        log.update({key: flag(source[key]) for key in FLAG_FIELDS if key in source})
        if log.get("batteryCycles") is None:
            log["batteryCycles"] = number(device.get("batteryCycles"))

        voltage, current = log.get("voltageInput"), log.get("currentInput")
        if voltage is not None and current is not None:
            log["inputPower"] = round(voltage * current, 2)

        balance = source.get("batteryBalanceStatus")
        if isinstance(balance, dict) or any(key in log for key in CELL_FIELDS):
            balance = balance if isinstance(balance, dict) else {}
            if (
                "batteryBalanceStatus" in source
                and source["batteryBalanceStatus"] is not None
            ):
                log["batteryBalanceStatus"] = {
                    key: balance.get(key)
                    for key in ("balanceStatus", "evaluation", "action", "starNum")
                }
            log["batteryVoltageDiff"] = balance_spread(
                balance, tuple(log.get(key) for key in CELL_FIELDS)
            )
        return cls(metadata, log, last_report, stale)


class WaliCoordinator(DataUpdateCoordinator[WaliSnapshot]):
    """Poll the device list and report failures to Home Assistant."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.device_id = str(entry.data["device_id"])
        self.scan_interval_seconds = entry.options.get(
            "scan_interval", entry.data.get("scan_interval", LEGACY_SCAN_INTERVAL)
        )
        self._client = (
            WaliClient(
                async_get_clientsession(hass),
                entry.data.get("api_url", DEFAULT_API_URL),
                entry.data["token"],
            )
            if entry.data.get("token")
            else None
        )
        self._retry_at = 0.0
        self._entry = entry
        self._usb_port = entry.options.get("usb_port", "")
        self._nut_host = entry.options.get("nut_host", "")
        self._nut_port = entry.options.get("nut_port", 3493)
        self._nut_ups = entry.options.get("nut_ups", "ups")
        self._ble_address = entry.options.get("ble_address", "")
        self._local_samples: dict[str, tuple[dict, datetime]] = {}
        self._local_tasks: dict[str, asyncio.Task] = {}
        self._ble_due = 0.0
        self._cloud_due = 0.0
        self._cloud_task: asyncio.Task | None = None
        self._cloud_device: dict[str, Any] = {}
        self._registry = device_registry.async_get(hass)
        if known := self._registry.async_get_device_by_identifier(
            (DOMAIN, self.device_id), entry.entry_id
        ):
            self._cloud_device.update(
                nickname=known.name,
                model=known.model,
                sysSwVer=known.sw_version,
                sysHwVer=known.hw_version,
            )
        self._cloud_error: Exception | None = None
        self._cloud_at = 0.0
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="UPS Wali",
            update_interval=timedelta(seconds=self.scan_interval_seconds),
            always_update=False,
        )

    @property
    def device_info(self) -> DeviceInfo:
        """Group all entities under the existing device registry identifier."""
        device = self.data.device
        return DeviceInfo(
            identifiers={(DOMAIN, self.device_id)},
            name=device["nickname"] or self._entry.title,
            manufacturer="瓦力 (Wali)",
            model=device["model"] or device["realModel"],
            sw_version=device["sysSwVer"],
            hw_version=device["sysHwVer"],
            configuration_url=WALI_URL,
        )

    async def _read_cloud(self) -> dict[str, Any]:
        if self._client is None:
            raise UpdateFailed("Wali Cloud is not configured")
        remaining = self._retry_at - monotonic()
        if remaining > 0:
            raise UpdateFailed(
                "Waiting for Wali Cloud rate limit", retry_after=remaining
            )
        try:
            device = await self._client.async_device(self.device_id)
        except WaliAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except WaliRateLimit as err:
            delay = max(self.scan_interval_seconds, err.retry_after)
            self._retry_at = monotonic() + delay
            raise UpdateFailed(str(err), retry_after=delay) from err
        except WaliError as err:
            raise UpdateFailed(str(err)) from err

        if device is None:
            raise UpdateFailed(
                "The configured UPS was not present in the Wali Cloud device list"
            )
        return device

    async def _cache_cloud(self) -> None:
        try:
            async with asyncio.timeout(15):
                self._cloud_device = await self._read_cloud()
        except (UpdateFailed, ConfigEntryAuthFailed, TimeoutError) as error:
            if isinstance(error, ConfigEntryAuthFailed) and not isinstance(
                self._cloud_error, ConfigEntryAuthFailed
            ):
                self._entry.async_start_reauth(self.hass)
            self._cloud_error = error
        else:
            self._cloud_error = None
            self._cloud_at = monotonic()
            known = self._registry.async_get_device_by_identifier(
                (DOMAIN, self.device_id), self._entry.entry_id
            )
            if known:
                metadata = {
                    key: self._cloud_device.get(field)
                    for key, field in (
                        ("name", "nickname"),
                        ("model", "model"),
                        ("sw_version", "sysSwVer"),
                        ("hw_version", "sysHwVer"),
                    )
                }
                changes = {
                    key: value
                    for key, value in metadata.items()
                    if value and getattr(known, key) != value
                }
                if changes:
                    self._registry.async_update_device(known.id, **changes)
        finally:
            self._cloud_due = max(monotonic() + 60, self._retry_at)

    def _merge(self) -> WaliSnapshot:
        now = datetime.now(UTC)
        cloud = WaliSnapshot.from_device(self._cloud_device, now)
        recent = (
            self._cloud_error is None
            and monotonic() - self._cloud_at <= TELEMETRY_MAX_AGE
        )
        if not recent:
            cloud.device.update(status=None, statusEx=None)
        log = dict(cloud.log) if recent and cloud.stale is False else {}
        sources = {key: "cloud" for key, value in log.items() if value is not None}
        # Derive watts and cell spread within each source, before overlaying fields.
        primary = "cloud"
        last_report = cloud.last_report
        stale = cloud.stale
        usb_port = None
        for name in ("ble", "nut", "usb"):
            if name not in self._local_samples:
                continue
            fields, sampled_at = self._local_samples[name]
            sample = WaliSnapshot.from_device(
                {"log": {**fields, "ts": sampled_at.timestamp()}}, now
            )
            measured = {
                key: value for key, value in sample.log.items() if value is not None
            }
            # Keep Recorder's accumulated energy on one meter; offsets between
            # the hardware and cloud counters have not been established.
            if self._client is not None:
                measured.pop("totalConsumption", None)
            if measured and sample.stale is False:
                log.update(measured)
                sources.update(dict.fromkeys(measured, name))
                primary, last_report, stale = name, sampled_at, False
                if name == "usb":
                    usb_port = fields.get("_usb_port")
        return WaliSnapshot(
            cloud.device,
            log,
            last_report,
            stale,
            primary,
            frozenset(key for key, source in sources.items() if source == "usb"),
            sources,
            usb_port,
        )

    def _publish_supplement(self, task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception() is None and self.data:
            snapshot = self._merge()
            if snapshot.source != "cloud":
                self.async_set_updated_data(snapshot)

    async def _cache_local(self, source: str) -> None:
        try:
            if source == "nut":
                fields = await async_read_nut(
                    self._nut_host, self._nut_port, self._nut_ups
                )
            else:
                fields = await async_read_ble(self.hass, self._ble_address)
        except LocalError:
            self._local_samples.pop(source, None)
        else:
            self._local_samples[source] = (fields, datetime.now(UTC))
        finally:
            if source == "ble":
                self._ble_due = monotonic() + 30

    def _schedule_local(self) -> list[asyncio.Task]:
        pending = []
        for source, enabled in (
            ("nut", self._nut_host),
            ("ble", self._ble_address and monotonic() >= self._ble_due),
        ):
            task = self._local_tasks.get(source)
            if enabled and (task is None or task.done()):
                task = self._local_tasks[source] = (
                    self._entry.async_create_background_task(
                        self.hass,
                        self._cache_local(source),
                        f"UPS Wali {source} telemetry",
                    )
                )
                task.add_done_callback(self._publish_supplement)
            if task is not None and not task.done():
                pending.append(task)
        return pending

    async def _async_update_data(self) -> WaliSnapshot:
        if not (self._usb_port or self._nut_host or self._ble_address):
            return WaliSnapshot.from_device(await self._read_cloud(), datetime.now(UTC))
        pending = self._schedule_local()
        if self._usb_port:
            reserved = ()
            if self._usb_port == AUTO_USB_PORT:
                reserved = tuple(
                    sorted(
                        port
                        for entry in self.hass.config_entries.async_entries(DOMAIN)
                        if entry.entry_id != self._entry.entry_id
                        and PORT_PATTERN.fullmatch(
                            port := entry.options.get("usb_port") or ""
                        )
                    )
                )
            try:
                fields = await async_read_local(self._usb_port, *reserved)
            except LocalError:
                self._local_samples.pop("usb", None)
            else:
                self._local_samples["usb"] = (fields, datetime.now(UTC))
        if pending and self._merge().source == "cloud":
            await asyncio.wait(pending, timeout=1 if self._client else None)

        snapshot = self._merge()
        local = snapshot.source != "cloud"
        if self._client is None:
            if not local:
                raise UpdateFailed("Local UPS telemetry is unavailable")
            return snapshot

        task = self._cloud_task
        cloud_fallback = not local and not isinstance(
            self._cloud_error, ConfigEntryAuthFailed
        )
        if (task is None or task.done()) and (
            monotonic() >= self._cloud_due
            or (cloud_fallback and monotonic() >= self._retry_at)
        ):
            task = self._cloud_task = self._entry.async_create_background_task(
                self.hass, self._cache_cloud(), "UPS Wali cloud telemetry"
            )
            if local:
                _, pending = await asyncio.wait({task}, timeout=0.15)
                if pending:
                    task.add_done_callback(self._publish_supplement)
        if local:
            return self._merge()
        if task is not None:
            await task
        snapshot = self._merge()
        if snapshot.source != "cloud":
            return snapshot
        if self._cloud_error is not None:
            raise UpdateFailed(
                "Local and Wali Cloud telemetry are unavailable"
            ) from self._cloud_error
        return WaliSnapshot.from_device(self._cloud_device, datetime.now(UTC))
