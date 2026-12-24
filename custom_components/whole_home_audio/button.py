"""All-zones-off button entity for Whole Home Audio."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, INTEGRATION_NAME
from .coordinator import StreamCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: StreamCoordinator = entry.runtime_data
    async_add_entities([AllZonesOffButton(entry, coordinator)])


class AllZonesOffButton(ButtonEntity):
    """Turns off every amp zone configured for this stream entry."""

    _attr_has_entity_name = True
    _attr_name = "All Zones Off"
    _attr_icon = "mdi:power-off"

    def __init__(self, entry: ConfigEntry, coordinator: StreamCoordinator) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_all_zones_off"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=coordinator.settings.stream_name,
            manufacturer=INTEGRATION_NAME,
            model="Shared Audio Stream",
        )

    async def async_press(self) -> None:
        await self._coordinator.all_zones_off()
