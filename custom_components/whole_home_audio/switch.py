"""Preset switches playing a source in rooms or room groups."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    INTEGRATION_NAME,
    hub_device_identifier,
    preset_switch_unique_id,
)
from .coordinator import AudioHub, PresetSettings


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    hub: AudioHub = entry.runtime_data.hub
    async_add_entities(PresetSwitch(entry, hub, preset) for preset in hub.all_presets())


class PresetSwitch(SwitchEntity):
    """Stateful opt-in switch pairing a room group and/or rooms with a source."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:speaker-multiple"

    def __init__(
        self,
        entry: ConfigEntry,
        hub: AudioHub,
        preset: PresetSettings,
    ) -> None:
        self._hub = hub
        self._preset = preset
        self._attr_unique_id = preset_switch_unique_id(entry.entry_id, preset.preset_id)
        self._attr_name = preset.name
        self._attr_device_info = DeviceInfo(
            identifiers={hub_device_identifier(entry.entry_id)},
            name=hub.settings.hub_name,
            manufacturer=INTEGRATION_NAME,
            model="Multi-Zone Audio Hub",
        )

    @property
    def is_on(self) -> bool:
        return self._hub.is_preset_active(self._preset.preset_id)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        group = (
            self._hub.room_groups.get(self._preset.group_id)
            if self._preset.group_id
            else None
        )
        return {
            "source_name": self._preset.source_name,
            "group_id": self._preset.group_id or None,
            "group_name": group.name if group is not None else None,
            "zones": list(self._preset.zone_entities),
            "active_zones": self._hub.preset_active_zones(self._preset.preset_id),
            "volume": self._preset.volume,
            "exclusive": self._preset.exclusive,
        }

    async def async_added_to_hass(self) -> None:
        stream = self._hub.get_stream(self._preset.source_name)
        if stream is not None:
            self.async_on_remove(stream.add_listener(self.async_write_ha_state))

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._hub.activate_preset(self._preset.preset_id)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._hub.deactivate_preset(self._preset.preset_id)
