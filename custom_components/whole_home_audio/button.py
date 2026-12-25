"""Hub-level All Zones Off button entity for Whole Home Audio."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    INTEGRATION_NAME,
    all_zones_off_unique_id,
    hub_device_identifier,
)
from .coordinator import AudioHub


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    hub: AudioHub = entry.runtime_data.hub
    async_add_entities([AllZonesOffButton(entry, hub)])


class AllZonesOffButton(ButtonEntity):
    """Turns off every amp zone configured on this Whole Home Audio hub."""

    _attr_has_entity_name = True
    _attr_name = "All Zones Off"
    _attr_icon = "mdi:power-off"

    def __init__(self, entry: ConfigEntry, hub: AudioHub) -> None:
        self._hub = hub
        self._attr_unique_id = all_zones_off_unique_id(entry.entry_id)
        self._attr_device_info = DeviceInfo(
            identifiers={hub_device_identifier(entry.entry_id)},
            name=hub.settings.hub_name,
            manufacturer=INTEGRATION_NAME,
            model="Multi-Zone Audio Hub",
        )

    async def async_press(self) -> None:
        await self._hub.all_zones_off()
