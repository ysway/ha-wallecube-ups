"""Numeric readings, diagnostics, and compatible legacy text sensors."""

from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import callback
from homeassistant.helpers.icon import icon_for_battery_level

from .coordinator import CELL_FIELDS
from .entity import WaliEntity

VOLT = UnitOfElectricPotential.VOLT
AMP = UnitOfElectricCurrent.AMPERE
WATT = UnitOfPower.WATT
DIAGNOSTIC = EntityCategory.DIAGNOSTIC

LEGACY_FLAGS = {
    "charging_status": ("充电中", "未充电"),
    "discharging_status": ("放电中", "未放电"),
    "ac_status": ("正常", "断电"),
    "overload_status": ("过载", "正常"),
}


@dataclass(frozen=True, kw_only=True)
class WaliSensorDescription(SensorEntityDescription):
    """Map a sensor to a field in the current device snapshot."""

    field: str
    telemetry: bool = True


def measurement(
    key, field, name, device_class, unit, precision=2, *, translation_key=None
):
    """Describe a live numeric reading with standard HA measurement metadata."""
    return WaliSensorDescription(
        key=key,
        field=field,
        name=name,
        translation_key=translation_key,
        device_class=device_class,
        native_unit_of_measurement=unit,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=precision,
    )


SENSORS = (
    WaliSensorDescription(
        key="status",
        field="statusEx",
        name="UPS 状态",
        telemetry=False,
        icon="mdi:power-plug",
    ),
    WaliSensorDescription(
        key="nickname",
        field="nickname",
        name="UPS 昵称",
        telemetry=False,
        icon="mdi:label",
    ),
    WaliSensorDescription(
        key="model",
        field="model",
        name="UPS 型号",
        telemetry=False,
        icon="mdi:information",
    ),
    measurement(
        "input_voltage", "voltageInput", "UPS 输入电压", SensorDeviceClass.VOLTAGE, VOLT
    ),
    measurement(
        "input_current", "currentInput", "UPS 输入电流", SensorDeviceClass.CURRENT, AMP
    ),
    measurement(
        "input_power",
        "inputPower",
        None,
        SensorDeviceClass.POWER,
        WATT,
        translation_key="input_power",
    ),
    measurement(
        "output_voltage", "voltageOut", "UPS 输出电压", SensorDeviceClass.VOLTAGE, VOLT
    ),
    measurement(
        "output_current", "currentOut", "UPS 输出电流", SensorDeviceClass.CURRENT, AMP
    ),
    measurement(
        "output_power", "pwrOut", "UPS 输出功率", SensorDeviceClass.POWER, WATT
    ),
    measurement(
        "battery_capacity",
        "batteryCapacity",
        "UPS 电池容量",
        SensorDeviceClass.BATTERY,
        PERCENTAGE,
        0,
    ),
    measurement(
        "battery_voltage",
        "batteryVoltage",
        "UPS 电池电压",
        SensorDeviceClass.VOLTAGE,
        VOLT,
    ),
    measurement(
        "battery_health", "batteryHealth", "UPS 电池健康度", None, PERCENTAGE, 0
    ),
    measurement(
        "battery_temperature",
        "bt",
        "UPS 电池温度",
        SensorDeviceClass.TEMPERATURE,
        UnitOfTemperature.CELSIUS,
        1,
    ),
    WaliSensorDescription(
        key="battery_cycles",
        field="batteryCycles",
        name="UPS 电池循环次数",
        icon="mdi:counter",
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    measurement(
        "charging_current",
        "chargingCurrent",
        "UPS 充电电流",
        SensorDeviceClass.CURRENT,
        AMP,
    ),
    measurement(
        "battery_remaining_time",
        "leftSecs",
        "UPS 电池剩余时间",
        SensorDeviceClass.DURATION,
        UnitOfTime.SECONDS,
        0,
    ),
    WaliSensorDescription(
        key="charging_status",
        field="charging",
        name="UPS 充电状态",
        icon="mdi:battery-charging",
    ),
    WaliSensorDescription(
        key="discharging_status",
        field="discharging",
        name="UPS 放电状态",
        icon="mdi:battery-arrow-down",
    ),
    WaliSensorDescription(
        key="ac_status", field="acOk", name="UPS 市电状态", icon="mdi:power-plug"
    ),
    WaliSensorDescription(
        key="overload_status", field="overLoad", name="UPS 过载状态", icon="mdi:alert"
    ),
    WaliSensorDescription(
        key="total_consumption",
        field="totalConsumption",
        name="UPS 总耗电量",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
    ),
    WaliSensorDescription(
        key="ip_address",
        field="ipAddr",
        name="UPS IP地址",
        telemetry=False,
        icon="mdi:ip-network",
    ),
    WaliSensorDescription(
        key="mac_address",
        field="macAddr",
        name="UPS MAC地址",
        telemetry=False,
        icon="mdi:network",
    ),
    WaliSensorDescription(
        key="telemetry_source",
        field="source",
        translation_key="telemetry_source",
        telemetry=False,
        device_class=SensorDeviceClass.ENUM,
        options=["usb", "nut", "ble", "cloud"],
        entity_category=DIAGNOSTIC,
    ),
    WaliSensorDescription(
        key="last_report",
        field="last_report",
        translation_key="last_report",
        telemetry=False,
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=DIAGNOSTIC,
    ),
    WaliSensorDescription(
        key="system_firmware",
        field="sysSwVer",
        translation_key="system_firmware",
        telemetry=False,
        entity_category=DIAGNOSTIC,
        icon="mdi:chip",
    ),
    WaliSensorDescription(
        key="ups_firmware",
        field="upsSwVer",
        translation_key="ups_firmware",
        telemetry=False,
        entity_category=DIAGNOSTIC,
        icon="mdi:chip",
    ),
)

OPTIONAL_SENSORS = (
    *(
        measurement(
            f"battery_cell_{index}_voltage",
            field,
            f"UPS 电池单体{index}电压",
            SensorDeviceClass.VOLTAGE,
            VOLT,
            3,
        )
        for index, field in enumerate(CELL_FIELDS, start=1)
    ),
    WaliSensorDescription(
        key="battery_balance_status",
        field="batteryBalanceStatus",
        name="UPS 电池均衡状态",
        icon="mdi:scale-balance",
    ),
    measurement(
        "battery_voltage_diff",
        "batteryVoltageDiff",
        "UPS 电池电压差",
        SensorDeviceClass.VOLTAGE,
        UnitOfElectricPotential.MILLIVOLT,
        0,
    ),
)


async def async_setup_entry(hass, entry, async_add_entities):
    """Register baseline sensors and any capabilities reported by the device."""
    coordinator = entry.runtime_data
    async_add_entities(WaliSensor(coordinator, description) for description in SENSORS)
    added: set[str] = set()

    @callback
    def add_optional_sensors() -> None:
        new = [
            description
            for description in OPTIONAL_SENSORS
            if description.field in coordinator.data.log
            and description.key not in added
        ]
        if new:
            added.update(description.key for description in new)
            async_add_entities(
                WaliSensor(coordinator, description) for description in new
            )

    add_optional_sensors()
    if len(added) != len(OPTIONAL_SENSORS):
        entry.async_on_unload(coordinator.async_add_listener(add_optional_sensors))


class WaliSensor(WaliEntity, SensorEntity):
    """Display one cloud measurement or diagnostic field."""

    entity_description: WaliSensorDescription

    def __init__(self, coordinator, description: WaliSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._attr_has_entity_name = description.translation_key is not None

    @property
    def available(self) -> bool:
        return super().available and (
            not self.entity_description.telemetry
            or self.coordinator.data.telemetry_available
        )

    @property
    def native_value(self) -> str | int | float | datetime | None:
        desc = self.entity_description
        data = self.coordinator.data
        if desc.key == "telemetry_source":
            return data.source
        if desc.key == "last_report":
            return data.last_report
        if not desc.telemetry:
            return data.device[desc.field]

        value = data.log.get(desc.field)
        if desc.key in LEGACY_FLAGS:
            return None if value is None else LEGACY_FLAGS[desc.key][not value]
        if desc.key == "battery_balance_status":
            return value.get("balanceStatus") if value else None
        return value

    @property
    def icon(self) -> str | None:
        key = self.entity_description.key
        log = self.coordinator.data.log if self.available else {}
        if key == "battery_capacity":
            return icon_for_battery_level(
                log.get("batteryCapacity"), log.get("charging") is True
            )
        if key == "charging_status" and log.get("charging") is False:
            return "mdi:battery"
        if key == "ac_status" and log.get("acOk") is False:
            return "mdi:power-plug-off"
        if key == "overload_status" and log.get("overLoad") is True:
            return "mdi:alert-circle"
        return super().icon

    @property
    def extra_state_attributes(self) -> dict | None:
        key = self.entity_description.key
        data = self.coordinator.data
        if key == "telemetry_source":
            return {
                "usb_fields": sorted(data.local_fields),
                "field_sources": data.field_sources,
                "usb_port": data.usb_port,
            }
        if key == "status":
            log = data.log if self.available and data.telemetry_available else {}
            states = {
                "acOk": ("正常", "断电"),
                "charging": ("是", "否"),
                "discharging": ("是", "否"),
                "overLoad": ("是", "否"),
            }
            labels = {
                "acOk": "市电状态",
                "charging": "充电中",
                "discharging": "放电中",
                "overLoad": "过载",
            }
            return {
                **{
                    labels[field]: states[field][not log[field]]
                    if log.get(field) is not None
                    else None
                    for field in states
                },
                "刷新间隔": f"{self.coordinator.scan_interval_seconds}秒",
            }
        if key == "battery_remaining_time":
            seconds = data.log.get("leftSecs")
            if seconds is not None and seconds >= 0:
                hours, remainder = divmod(int(seconds), 3600)
                minutes = remainder // 60
                return {
                    "格式化时间": f"{hours}小时{minutes}分钟",
                    "小时": hours,
                    "分钟": minutes,
                }
        if key == "battery_balance_status" and (
            balance := data.log.get("batteryBalanceStatus")
        ):
            return {
                "评估": balance["evaluation"],
                "建议": balance["action"],
                "星级": balance["starNum"],
            }
        if key in ("system_firmware", "ups_firmware"):
            field = "sysHwVer" if key == "system_firmware" else "upsHwVer"
            return {"hardware_version": data.device[field]}
        return None
