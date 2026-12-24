"""Per-zone join/leave switches for Whole Home Audio."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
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
    if not coordinator.settings.create_join_switches:
        return
    async_add_entities(
        [
            ZoneJoinSwitch(hass, entry, coordinator, zone_id)
            for zone_id in coordinator.settings.zone_entities
        ]
    )


class ZoneJoinSwitch(SwitchEntity):
    """One-tap switch to join or remove a zone from a stream."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:speaker-multiple"

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: StreamCoordinator,
        zone_entity_id: str,
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self._zone_entity_id = zone_entity_id
        slug = zone_entity_id.replace(".", "_")
        self._attr_unique_id = f"{entry.entry_id}_join_{slug}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=coordinator.settings.stream_name,
            manufacturer=INTEGRATION_NAME,
            model="Shared Audio Stream",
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
