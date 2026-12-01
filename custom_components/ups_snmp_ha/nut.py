"""Read Wali telemetry from a Network UPS Tools server."""

from __future__ import annotations

import asyncio
import math
import re

from .local import LocalError

UPS_NAME_PATTERN = re.compile(r"[A-Za-z0-9_.-]+")
_VARIABLE = re.compile(r'VAR ([^ ]+) ([^ ]+) "((?:[^"\\]|\\.)*)"')
_READ_TIMEOUT = 5
_NUMERIC_FIELDS = {
    "battery.charge": ("batteryCapacity", 0, 100),
    "battery.runtime": ("leftSecs", 0, math.inf),
    "battery.voltage": ("batteryVoltage", 0, math.inf),
    "battery.temperature": ("bt", -273.15, math.inf),
    "input.voltage": ("voltageInput", 0, math.inf),
    "input.current": ("currentInput", 0, math.inf),
    "input.realpower": ("inputPower", 0, math.inf),
    "output.voltage": ("voltageOut", 0, math.inf),
    "output.current": ("currentOut", 0, math.inf),
    "ups.realpower": ("pwrOut", 0, math.inf),
}
_CHARGER_STATES = {"charging", "discharging", "floating", "resting"}


async def async_read_nut(host: str, port: int, ups_name: str) -> dict:
    """Return available Wali log fields from one read-only NUT snapshot."""
    if not host or not 1 <= port <= 65535 or not UPS_NAME_PATTERN.fullmatch(ups_name):
        raise LocalError("Invalid NUT server address or UPS name")
    try:
        variables = await asyncio.wait_for(
            _read_variables(host, port, ups_name), timeout=_READ_TIMEOUT
        )
    except asyncio.TimeoutError as err:
        raise LocalError("NUT server timed out") from err
    except (OSError, ValueError) as err:
        raise LocalError("Could not read NUT server response") from err

    values = _to_log(variables)
    if not values:
        raise LocalError("NUT UPS returned no usable telemetry")
    return values


async def _read_variables(host: str, port: int, ups_name: str) -> dict[str, str]:
    reader, writer = await asyncio.open_connection(host, port, limit=4096)
    try:
        return await _list_variables(reader, writer, ups_name)
    finally:
        writer.close()


async def _list_variables(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, ups_name: str
) -> dict[str, str]:
    query = f"LIST VAR {ups_name}"
    writer.write(f"{query}\n".encode("ascii"))
    await writer.drain()
    if await _read_line(reader) != f"BEGIN {query}":
        raise LocalError("Invalid NUT LIST VAR header")

    variables = {}
    while (line := await _read_line(reader)) != f"END {query}":
        match = _VARIABLE.fullmatch(line)
        if not match or match[1] != ups_name or match[2] in variables:
            raise LocalError("Invalid NUT LIST VAR entry")
        variables[match[2]] = re.sub(r"\\(.)", r"\1", match[3])
    return variables


async def _read_line(reader: asyncio.StreamReader) -> str:
    raw = await reader.readline()
    if not raw.endswith(b"\n"):
        raise LocalError("Incomplete NUT server response")
    line = raw.removesuffix(b"\n").removesuffix(b"\r").decode("utf-8", errors="replace")
    if line.startswith("ERR "):
        code = line.removeprefix("ERR ").partition(" ")[0]
        raise LocalError(f"NUT server rejected the query ({code})")
    return line


def _to_log(variables: dict[str, str]) -> dict:
    values = {}
    for variable, (field, minimum, maximum) in _NUMERIC_FIELDS.items():
        try:
            value = float(variables.get(variable, ""))
        except ValueError:
            continue
        if math.isfinite(value) and minimum <= value <= maximum:
            values[field] = value

    flags = set(variables.get("ups.status", "").split())
    online = "OL" in flags
    on_battery = "OB" in flags
    if online != on_battery:
        values["acOk"] = online
    if online or on_battery or "OVER" in flags:
        values["overLoad"] = "OVER" in flags

    charger = variables.get("battery.charger.status")
    if charger in _CHARGER_STATES:
        values["charging"] = charger == "charging"
        values["discharging"] = charger == "discharging"
    elif online or on_battery or flags.intersection({"CHRG", "DISCHRG"}):
        values["charging"] = "CHRG" in flags
        values["discharging"] = "DISCHRG" in flags
    return values
