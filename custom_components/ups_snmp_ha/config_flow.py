"""Set up a UPS and allow its cloud token and poll interval to be changed."""

import re
from typing import Any
from uuid import uuid4

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import WaliAuthError, WaliClient, WaliError, WaliRateLimit, device_name
from .const import (
    DEFAULT_API_URL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    LEGACY_SCAN_INTERVAL,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .local import AUTO_USB_PORT, PORT_PATTERN

TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
SOURCE_DEFAULTS = {
    "usb_port": "",
    "nut_host": "",
    "nut_port": 3493,
    "nut_ups": "ups",
    "ble_address": "",
}
SOURCE_KEYS = ("usb_port", "nut_host", "ble_address")


def source_schema(options):
    return {
        vol.Optional(key, description={"suggested_value": options.get(key, default)}): (
            vol.All(vol.Coerce(int), vol.Range(min=1, max=65535))
            if key == "nut_port"
            else str
        )
        for key, default in SOURCE_DEFAULTS.items()
    }


def source_options(user_input):
    options = {
        key: user_input.get(key, default) for key, default in SOURCE_DEFAULTS.items()
    }
    for key in ("usb_port", "nut_host", "nut_ups", "ble_address"):
        options[key] = options[key].strip()
    options["usb_port"] = options["usb_port"].lower()
    options["nut_ups"] = options["nut_ups"] or "ups"
    options["ble_address"] = options["ble_address"].upper()
    return options


def source_errors(hass, options, entry_id=None):
    errors = {}
    usb, host, address = (options[key] for key in SOURCE_KEYS)
    if usb and usb != AUTO_USB_PORT and not PORT_PATTERN.fullmatch(usb):
        errors["usb_port"] = "invalid_usb_port"
    if host and (any(char.isspace() for char in host) or "/" in host or "@" in host):
        errors["nut_host"] = "invalid_nut_host"
    if host and not re.fullmatch(r"[A-Za-z0-9_.-]+", options["nut_ups"]):
        errors["nut_ups"] = "invalid_nut_ups"
    if address and not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", address):
        errors["ble_address"] = "invalid_ble_address"
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.entry_id == entry_id:
            continue
        if usb and entry.options.get("usb_port") == usb:
            errors["usb_port"] = (
                "usb_auto_in_use" if usb == AUTO_USB_PORT else "usb_port_in_use"
            )
        if address and entry.options.get("ble_address") == address:
            errors["ble_address"] = "source_in_use"
        if host and all(
            entry.options.get(key) == options[key]
            for key in ("nut_host", "nut_port", "nut_ups")
        ):
            errors["nut_host"] = "source_in_use"
    return errors


def interval_schema(interval: int) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required("scan_interval", default=interval): vol.All(
                vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL)
            )
        }
    )


class UPSWaliConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Discover devices through Wali Cloud."""

    VERSION = 2

    def __init__(self) -> None:
        self._api_url = DEFAULT_API_URL
        self._token = ""
        self._devices: dict[str, dict[str, Any]] = {}
        self._device_id: str | None = None

    def _client(self, url: str, token: str) -> WaliClient:
        return WaliClient(async_get_clientsession(self.hass), url, token)

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            self._api_url = user_input["api_url"].strip() or DEFAULT_API_URL
            self._token = user_input.get("token", "").strip()
            if not self._token:
                return await self.async_step_local()
            else:
                try:
                    self._devices = {
                        str(device["imei"]): device
                        async for device in self._client(
                            self._api_url, self._token
                        ).async_devices()
                    }
                except WaliAuthError:
                    errors["base"] = "invalid_auth"
                except WaliRateLimit:
                    errors["base"] = "rate_limited"
                except WaliError:
                    errors["base"] = "cannot_connect"
                else:
                    if len(self._devices) > 1:
                        return await self.async_step_select_device()
                    if self._devices:
                        self._device_id = next(iter(self._devices))
                        return await self.async_step_scan_interval()
                    errors["base"] = "no_devices"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required("api_url", default=self._api_url): str,
                    vol.Optional("token"): TOKEN_SELECTOR,
                }
            ),
            errors=errors,
        )

    async def async_step_local(self, user_input=None):
        errors = {}
        options = {}
        if user_input is not None:
            options = source_options(user_input)
            errors = source_errors(self.hass, options)
            primary = next((key for key in SOURCE_KEYS if options[key]), None)
            if primary is None:
                errors["base"] = "source_required"
            if not errors:
                identity = options[primary]
                if primary == "nut_host":
                    identity = (
                        f"[{identity}]:{options['nut_port']}/{options['nut_ups']}"
                    )
                device_id = f"local:{primary}:{identity}"
                if primary == "usb_port" and identity == AUTO_USB_PORT:
                    device_id = f"{device_id}:{uuid4().hex}"
                await self.async_set_unique_id(device_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"UPS Wali ({identity})",
                    data={"device_id": device_id},
                    options={**options, "scan_interval": user_input["scan_interval"]},
                )
        return self.async_show_form(
            step_id="local",
            errors=errors,
            data_schema=interval_schema(DEFAULT_SCAN_INTERVAL).extend(
                source_schema(options)
            ),
        )

    async def async_step_select_device(self, user_input=None):
        if user_input is not None:
            self._device_id = user_input["device_id"]
            return await self.async_step_scan_interval()

        choices = {
            device_id: f"{device_name(device)} · {device_id}"
            for device_id, device in self._devices.items()
        }
        return self.async_show_form(
            step_id="select_device",
            data_schema=vol.Schema({vol.Required("device_id"): vol.In(choices)}),
            description_placeholders={"device_count": str(len(choices))},
        )

    async def async_step_scan_interval(self, user_input=None):
        device_id = self._device_id
        if device_id is None or device_id not in self._devices:
            return self.async_abort(reason="device_not_found")

        title = device_name(self._devices[device_id])
        if user_input is not None:
            await self.async_set_unique_id(device_id)
            self._abort_if_unique_id_configured()
            self._async_abort_entries_match({"device_id": device_id})
            return self.async_create_entry(
                title=title,
                data={
                    "api_url": self._api_url,
                    "token": self._token,
                    "device_id": device_id,
                    "scan_interval": user_input["scan_interval"],
                },
            )

        return self.async_show_form(
            step_id="scan_interval",
            data_schema=interval_schema(DEFAULT_SCAN_INTERVAL),
            description_placeholders={"device_name": title},
        )

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        entry = self._get_reauth_entry()
        errors = {}
        if user_input is not None:
            token = user_input["token"].strip()
            if not token:
                errors["token"] = "invalid_auth"
            else:
                try:
                    client = self._client(
                        entry.data.get("api_url", DEFAULT_API_URL), token
                    )
                    device = await client.async_device(str(entry.data["device_id"]))
                except WaliAuthError:
                    errors["base"] = "invalid_auth"
                except WaliRateLimit:
                    errors["base"] = "rate_limited"
                except WaliError:
                    errors["base"] = "cannot_connect"
                else:
                    if device is not None:
                        return self.async_update_reload_and_abort(
                            entry, data_updates={"token": token}
                        )
                    errors["base"] = "device_not_found"

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required("token"): TOKEN_SELECTOR}),
            description_placeholders={"device_name": entry.title},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return UPSWaliOptionsFlow()


class UPSWaliOptionsFlow(config_entries.OptionsFlowWithReload):
    """Set the polling interval and optionally bind this UPS to a USB port."""

    async def async_step_init(self, user_input=None):
        entry = self.config_entry
        interval = entry.options.get(
            "scan_interval", entry.data.get("scan_interval", LEGACY_SCAN_INTERVAL)
        )
        options = entry.options
        errors = {}
        if user_input is not None:
            interval = user_input["scan_interval"]
            options = source_options(user_input)
            errors = source_errors(self.hass, options, entry.entry_id)
            if not entry.data.get("token") and not any(
                options[key] for key in SOURCE_KEYS
            ):
                errors["base"] = "source_required"
            if not errors:
                return self.async_create_entry(
                    title="",
                    data={**entry.options, **options, "scan_interval": interval},
                )

        return self.async_show_form(
            step_id="init",
            data_schema=interval_schema(interval).extend(source_schema(options)),
            description_placeholders={"device_name": entry.title},
            errors=errors,
        )
