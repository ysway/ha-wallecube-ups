"""Common Home Assistant entity identity for UPS Wali."""

from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import WaliCoordinator


class WaliEntity(CoordinatorEntity[WaliCoordinator]):
    """Keep the legacy registry identifiers for a given device and description."""

    def __init__(self, coordinator: WaliCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.device_id}_{key}"
        self._attr_device_info = coordinator.device_info
