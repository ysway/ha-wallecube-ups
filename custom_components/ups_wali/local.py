"""Read one WalleCube W150 Feature report on a bound Linux USB port."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path

# Descriptor captured on interface 0 of the W150. Its report 2 has 176 data
# bits preceded by the report ID. Other descriptors need separate validation.
DESCRIPTOR_SHA256 = "592825018aaa910483dc5368dc4653eaaf142ff4374657ebfc9f0a4dc4c3b5a7"
PORT_PATTERN = re.compile(r"[1-9][0-9]*-[1-9][0-9]*(?:\.[1-9][0-9]*)*")
_REPORT_LENGTH = 23
_pending = {}


class LocalError(Exception):
    """The bound UPS could not provide verified local telemetry."""


def decode_report(report: bytes) -> dict:
    """Decode report 2 for the verified W150 descriptor."""
    if len(report) != _REPORT_LENGTH or report[0] != 2:
        raise LocalError("Unexpected W150 Feature report")
    # Offsets include the report-ID byte. Read only quantities cross-checked
    # against Wali Cloud; the temperature/current inside the battery collection
    # use firmware-specific encodings.
    flags = int.from_bytes(report[21:23], "little")
    values = {
        "acOk": bool(flags & (1 << 10)),
        "charging": bool(flags & (1 << 7)),
        "discharging": bool(flags & (1 << 8)),
        "overLoad": bool(flags & (1 << 2)),
    }
    if report[6] <= 100:
        values["batteryCapacity"] = report[6]
    runtime = int.from_bytes(report[9:11], "little")
    if runtime < 65535:
        values["leftSecs"] = runtime
    for key, offset in (
        ("batteryVoltage", 1),
        ("voltageOut", 13),
        ("currentOut", 15),
        ("voltageInput", 17),
        ("currentInput", 19),
    ):
        raw = int.from_bytes(report[offset : offset + 2], "little")
        if raw <= 32767:
            values[key] = raw / 1000
    if "voltageOut" in values and "currentOut" in values:
        values["pwrOut"] = round(values["voltageOut"] * values["currentOut"], 2)
    return values


def _read_local(port: str) -> dict:
    """Open the matching hidraw node read-only and bind its descriptor to the FD."""
    import fcntl
    import struct

    if not PORT_PATTERN.fullmatch(port):
        raise LocalError("Invalid physical USB port")
    for node in Path("/sys/class/hidraw").glob("hidraw*"):
        hid = (node / "device").resolve()
        if hid.parent.name != f"{port}:1.0" or not hid.name.startswith(
            "0003:04D8:D005."
        ):
            continue
        info = (hid / "uevent").read_text().splitlines()
        if "HID_NAME=WalleCube Smart UPS W150" not in info:
            continue
        descriptor = (hid / "report_descriptor").read_bytes()
        if hashlib.sha256(descriptor).hexdigest() != DESCRIPTOR_SHA256:
            raise LocalError("Unsupported W150 descriptor")
        expected_dev = (node / "dev").read_text().strip()
        with open(
            Path("/dev") / node.name, "rb", buffering=0, opener=_open_nonblocking
        ) as stream:
            fd = stream.fileno()
            st = os.fstat(fd)
            actual_dev = f"{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}"
            if not stat.S_ISCHR(st.st_mode) or actual_dev != expected_dev:
                raise LocalError("USB device node changed")
            # Read identity from this opened FD as well. Replug can recycle
            # minor numbers between the sysfs lookup and open().
            physical = bytearray(256)
            fcntl.ioctl(fd, _hid_ioctl(2, 5, len(physical)), physical)
            if b"HID_PHYS=" + physical.split(b"\0", 1)[0] not in [
                line.encode() for line in info
            ]:
                raise LocalError("USB physical path changed")
            raw_descriptor = bytearray(4100)
            struct.pack_into("=I", raw_descriptor, 0, len(descriptor))
            fcntl.ioctl(fd, _hid_ioctl(2, 2, len(raw_descriptor)), raw_descriptor)
            if raw_descriptor[4 : 4 + len(descriptor)] != descriptor:
                raise LocalError("USB descriptor changed")
            report = bytearray(_REPORT_LENGTH)
            report[0] = 2
            length = fcntl.ioctl(fd, _hid_ioctl(3, 7, _REPORT_LENGTH), report)
            if length != len(report):
                raise LocalError("Short W150 Feature report")
            return decode_report(report)
    raise LocalError("W150 USB interface not found on the configured port")


def _open_nonblocking(path, flags):
    return os.open(path, flags | os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOFOLLOW)


def _hid_ioctl(direction: int, command: int, size: int) -> int:
    """Linux asm-generic HID ioctl encoding used on arm64 and x86_64."""
    return (direction << 30) | (size << 16) | (ord("H") << 8) | command


async def _worker(port: str) -> dict:
    import asyncio

    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-B",
        "-S",
        __file__,
        port,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(2):
            output, _ = await process.communicate()
        if process.returncode or not output:
            raise LocalError("W150 USB telemetry unavailable")
        return json.loads(output)
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()


async def async_read_local(selector: str) -> dict:
    """Perform a bounded poll; never stack blocked kernel reads for a port."""
    import asyncio

    if not PORT_PATTERN.fullmatch(selector):
        raise LocalError("Invalid physical USB port")
    task = _pending.get(selector)
    if task is None:
        task = asyncio.create_task(_worker(selector))
        _pending[selector] = task

        def finished(completed):
            _pending.pop(selector, None)
            if not completed.cancelled():
                completed.exception()

        task.add_done_callback(finished)
    try:
        async with asyncio.timeout(3):
            return await asyncio.shield(task)
    except (TimeoutError, OSError, ValueError) as err:
        raise LocalError("W150 USB read failed or timed out") from err


if __name__ == "__main__":
    try:
        print(json.dumps(_read_local(sys.argv[1])))
    except (LocalError, OSError):
        sys.exit(1)
