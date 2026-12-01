"""Automation-friendly power, battery, and telemetry states."""

from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory

from .entity import WaliEntity


@dataclass(frozen=True, kw_only=True)
class WaliBinaryDescription(BinarySensorEntityDescription):
    """Map a binary sensor to a telemetry flag or a snapshot diagnostic."""

    field: str
    telemetry: bool = True


BINARY_SENSORS = (
    WaliBinaryDescription(
        key="mains_power",
        field="acOk",
        translation_key="mains_power",
        device_class=BinarySensorDeviceClass.POWER,
    ),
    WaliBinaryDescription(
        key="battery_charging",
        field="charging",
        translation_key="battery_charging",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
    ),
    WaliBinaryDescription(
        key="battery_discharging",
        field="discharging",
        translation_key="battery_discharging",
        icon="mdi:battery-arrow-down",
    ),
    WaliBinaryDescription(
        key="overload",
        field="overLoad",
        translation_key="overload",
        device_class=BinarySensorDeviceClass.PROBLEM,
    ),
    WaliBinaryDescription(
        key="cloud_connected",
        field="cloud_connected",
        translation_key="cloud_connected",
        telemetry=False,
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    WaliBinaryDescription(
        key="telemetry_stale",
        field="stale",
        translation_key="telemetry_stale",
        telemetry=False,
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


async def async_setup_entry(hass, entry, async_add_entities):
    """Register binary sensors using the same poll as the numeric sensors."""
    async_add_entities(
        WaliBinarySensor(entry.runtime_data, description)
        for description in BINARY_SENSORS
    )


class WaliBinarySensor(WaliEntity, BinarySensorEntity):
    """Interpret one boolean field without defaulting unknown states to off."""

    _attr_has_entity_name = True
    entity_description: WaliBinaryDescription

    def __init__(self, coordinator, description: WaliBinaryDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return super().available and (
            not self.entity_description.telemetry
            or self.coordinator.data.telemetry_available
        )

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        desc = self.entity_description
        return data.log.get(desc.field) if desc.telemetry else getattr(data, desc.field)
