"""Opt-in room/group preset switches and optional per-zone join switches."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    INTEGRATION_NAME,
    hub_device_identifier,
    join_switch_unique_id,
    preset_switch_unique_id,
    source_device_identifier,
)
from .coordinator import AudioHub, PresetSettings, StreamCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    hub: AudioHub = runtime.hub
    entities: list[SwitchEntity] = [
        PresetSwitch(entry, hub, preset) for preset in hub.all_presets()
    ]
    for coord in hub.all_streams():
        if not coord.settings.create_join_switches:
            continue
        for zone_id in coord.settings.zone_entities:
            entities.append(
                ZoneJoinSwitch(hass, entry, coord, zone_id, runtime.hub_device_id)
            )
    if entities:
        async_add_entities(entities)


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


class ZoneJoinSwitch(SwitchEntity):
    """Optional one-tap switch to join or remove a single zone from a source."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:speaker-multiple"

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: StreamCoordinator,
        zone_entity_id: str,
        hub_device_id: str,
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self._zone_entity_id = zone_entity_id
        source_name = coordinator.settings.source_name
        self._attr_unique_id = join_switch_unique_id(
            entry.entry_id, source_name, zone_entity_id
        )
        self._attr_device_info = DeviceInfo(
            identifiers={source_device_identifier(entry.entry_id, source_name)},
            via_device_id=hub_device_id,
            name=coordinator.settings.stream_name,
            manufacturer=INTEGRATION_NAME,
            model="Shared Audio Source",
        )

    @property
    def name(self) -> str:
        state = self._hass.states.get(self._zone_entity_id)
        if state is not None:
            friendly = state.attributes.get("friendly_name")
            if friendly:
                return str(friendly)
        ent = er.async_get(self._hass).async_get(self._zone_entity_id)
        if ent is not None and (ent.name or ent.original_name):
            return str(ent.name or ent.original_name)
        return self._zone_entity_id.split(".", 1)[-1].replace("_", " ").title()

    @property
    def is_on(self) -> bool:
        return self._coordinator.is_zone_joined(self._zone_entity_id)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._coordinator.add_listener(self.async_write_ha_state))

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._coordinator.join_zones([self._zone_entity_id])

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._coordinator.unjoin_zones([self._zone_entity_id])
