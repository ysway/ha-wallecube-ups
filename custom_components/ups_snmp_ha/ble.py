"""Read one WalleCube telemetry notification via Home Assistant Bluetooth."""

from __future__ import annotations

import asyncio
import re
from struct import Struct
from typing import TYPE_CHECKING

from .local import LocalError

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

BLE_ADDRESS_PATTERN = re.compile(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}")
BLE_SERVICE_UUID = "0000f0a1-0000-1000-8000-00805f9b34fb"
_TELEMETRY_UUID = "0000f0b1-0000-1000-8000-00805f9b34fb"
_CONNECT_TIMEOUT = 8
_REPORT_TIMEOUT = 4
_DISCONNECT_TIMEOUT = 3

# Layout documented by zuyan9 (0BSD).
# https://github.com/zuyan9/ha-wallecube-ble/blob/main/docs/ble-protocol.md#telemetry
_REPORT = Struct("<BB10H2h2H2IH")


def decode_ble_report(report: bytes | bytearray) -> dict:
    """Map a complete plaintext telemetry notification to Wali log fields."""
    if len(report) != _REPORT.size or report[0] != 0x51:
        raise LocalError("Unexpected WalleCube BLE telemetry frame")
    (
        _magic,
        _event,
        input_mv,
        input_ma,
        output_mv,
        output_ma,
        charge,
        battery_mv,
        cell_1,
        cell_2,
        cell_3,
        cell_4,
        battery_ma,
        temperature,
        cycles,
        seconds,
        energy_mwh,
        _faults,
        flags,
    ) = _REPORT.unpack(report)
    if not flags & 1:
        raise LocalError("Invalid WalleCube BLE telemetry status")

    values = {
        "voltageInput": input_mv / 1000,
        "currentInput": input_ma / 1000,
        "voltageOut": output_mv / 1000,
        "currentOut": output_ma / 1000,
        "pwrOut": round(output_mv * output_ma / 1_000_000, 2),
        "batteryVoltage": battery_mv / 1000,
        "chargingCurrent": max(0, battery_ma) / 1000,
        "batteryCycles": cycles,
        "totalConsumption": energy_mwh / 1_000_000,
        "acOk": bool(flags & 0x0400),
        "charging": bool(flags & 0x0080),
        "discharging": bool(flags & 0x0100),
        "overLoad": bool(flags & 0x0004),
    }
    if charge <= 1000:
        values["batteryCapacity"] = charge / 10
    if -400 <= temperature <= 850:
        values["bt"] = temperature / 10
    if 0 < seconds < 0xFFFF:
        values["leftSecs"] = seconds
    for index, millivolts in enumerate((cell_1, cell_2, cell_3, cell_4), start=1):
        if 0 < millivolts < 0xFFFF:
            values[f"batteryVoltage_{index}"] = millivolts / 1000
    return values


async def async_read_ble(hass: HomeAssistant, address: str) -> dict:
    """Connect to the bound advertiser, wait for one report, and disconnect."""
    if not BLE_ADDRESS_PATTERN.fullmatch(address):
        raise LocalError("Invalid WalleCube BLE address")
    if "bluetooth" not in hass.config.components:
        raise LocalError("Home Assistant Bluetooth is unavailable")
    address = address.upper()
    # Config validation and coordinator polling may overlap for the same device.
    locks = hass.data.setdefault(__name__, {})
    lock = locks.setdefault(address, asyncio.Lock())
    if lock.locked():
        raise LocalError("WalleCube BLE device is busy")
    async with lock:
        try:
            return await _async_read_notification(hass, address)
        except ImportError as err:
            raise LocalError("Home Assistant Bluetooth is unavailable") from err


async def _async_read_notification(hass: HomeAssistant, address: str) -> dict:
    # The Bluetooth integration provides these optional dependencies.
    from bleak import BleakClient
    from bleak.exc import BleakError
    from bleak_retry_connector import establish_connection
    from homeassistant.components import bluetooth

    info = bluetooth.async_last_service_info(hass, address, connectable=True)
    device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
    if info is None or device is None:
        raise LocalError("WalleCube BLE advertiser is out of connectable range")
    if BLE_SERVICE_UUID not in info.service_uuids:
        raise LocalError("Advertiser does not expose the WalleCube BLE service")

    report = asyncio.get_running_loop().create_future()

    def receive(_characteristic, data: bytearray) -> None:
        if not report.done():
            try:
                report.set_result(decode_ble_report(data))
            except LocalError:
                # Old firmware and links with insufficient MTU can send short frames.
                pass

    def disconnected(_client) -> None:
        if not report.done():
            report.set_result(None)

    client = None
    try:
        async with asyncio.timeout(_CONNECT_TIMEOUT):
            client = await establish_connection(
                BleakClient,
                device,
                "WalleCube UPS",
                disconnected_callback=disconnected,
                max_attempts=1,
            )
        service = client.services.get_service(BLE_SERVICE_UUID)
        characteristic = service and service.get_characteristic(_TELEMETRY_UUID)
        if characteristic is None or "notify" not in characteristic.properties:
            raise LocalError("WalleCube BLE telemetry characteristic is missing")

        async with asyncio.timeout(_REPORT_TIMEOUT):
            await client.start_notify(characteristic, receive)
            values = await report
        if values is None:
            raise LocalError("WalleCube BLE disconnected before sending telemetry")
        return values
    except (BleakError, EOFError, OSError) as err:
        raise LocalError("WalleCube BLE read failed or timed out") from err
    finally:
        report.cancel()
        if client is not None and client.is_connected:
            # Bleak automatically stops notifications on disconnect.
            try:
                async with asyncio.timeout(_DISCONNECT_TIMEOUT):
                    await client.disconnect()
            except (BleakError, EOFError, OSError):
                pass
