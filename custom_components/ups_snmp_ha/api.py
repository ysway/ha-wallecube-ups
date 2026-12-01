"""Read the current UPS snapshot and device metadata from Wali Cloud."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from yarl import URL

# Wali Cloud accepts the web client's User-Agent and rejects the former
# integration User-Agent with HTTP 403 before checking the token.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
TIMEOUT = ClientTimeout(total=10)


class WaliError(Exception):
    """The cloud request failed."""


class WaliAuthError(WaliError):
    """The cloud did not accept the token."""


class WaliRateLimit(WaliError):
    """Wali Cloud asked the client to slow down."""

    def __init__(self, retry_after: str | None) -> None:
        super().__init__("Wali Cloud rate limit exceeded (HTTP 429)")
        self.retry_after = 60
        if retry_after is None:
            return
        try:
            self.retry_after = max(1, int(retry_after))
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(retry_after).astimezone(UTC)
                self.retry_after = max(
                    1, (retry_at - datetime.now(UTC)).total_seconds()
                )
            except (ValueError, OverflowError):
                pass


def device_name(device: dict[str, Any]) -> str:
    """Name a device for display in the config flow."""
    name = device.get("nickname") or "UPS Wali"
    model = device.get("model") or device.get("realModel")
    return f"{name} ({model})" if model else name


class WaliClient:
    """Use the same client for discovery, reauthentication, and polling."""

    def __init__(self, session: ClientSession, api_url: str, token: str) -> None:
        self._session = session
        self._api_url = api_url
        self._headers = {
            "Authorization": f"Bearer {token}",
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "AppVersion": "101",
            "Accept-Language": "zh_CN",
        }

    async def _get_page(self, url: URL) -> dict[str, Any]:
        try:
            async with self._session.get(
                url, headers=self._headers, timeout=TIMEOUT, allow_redirects=False
            ) as response:
                if response.status == 401:
                    raise WaliAuthError("Wali Cloud rejected the token")
                if response.status == 429:
                    raise WaliRateLimit(response.headers.get("Retry-After"))
                if response.status != 200:
                    raise WaliError(f"Wali Cloud returned HTTP {response.status}")
                payload = await response.json()
        except (ClientError, TimeoutError, ValueError) as err:
            raise WaliError("Could not read the Wali Cloud response") from err

        if not isinstance(payload, dict):
            raise WaliError("Unexpected Wali Cloud response")
        code = payload.get("code")
        if code in (401, "401"):
            raise WaliAuthError("Wali Cloud rejected the token")
        if code in (429, "429"):
            raise WaliRateLimit(None)
        if code not in (None, 200, "200") or not isinstance(payload.get("data"), list):
            raise WaliError("Unexpected Wali Cloud device list")
        return payload

    async def async_devices(self) -> AsyncIterator[dict[str, Any]]:
        """Yield configured devices, following pagination on the same endpoint."""
        try:
            start_url = URL(self._api_url)
            if start_url.scheme not in ("http", "https") or not start_url.host:
                raise ValueError
            if start_url.user is not None:
                raise ValueError
            origin = start_url.origin()
        except ValueError as err:
            raise WaliError("Invalid Wali API URL") from err

        url = start_url
        seen: set[URL] = set()
        while url not in seen:
            seen.add(url)
            page = await self._get_page(url)
            for device in page["data"]:
                if isinstance(device, dict) and device.get("imei"):
                    yield device

            pagination = page.get("pagination")
            next_page = (
                pagination.get("nextPageUrl") if isinstance(pagination, dict) else None
            )
            if not isinstance(next_page, str) or not next_page:
                return
            try:
                url = url.join(URL(next_page))
                if (
                    url.origin() != origin
                    or url.path != start_url.path
                    or url.user is not None
                ):
                    raise ValueError
            except ValueError as err:
                raise WaliError("Invalid Wali Cloud pagination URL") from err

        raise WaliError("Repeated Wali Cloud pagination URL")

    async def async_device(self, device_id: str) -> dict[str, Any] | None:
        """Find one device by its stable IMEI."""
        async for device in self.async_devices():
            if str(device["imei"]) == device_id:
                return device
        return None
