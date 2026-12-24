"""Whole Home Audio integration setup and lifecycle."""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event

from .const import (
    ATTR_ZONES,
    CONF_BACKING_PLAYER,
    CONF_CREATE_JOIN_SWITCHES,
    CONF_IDLE_TIMEOUT_S,
    CONF_MAX_VOLUME,
    CONF_POWER_OFF_DEBOUNCE_S,
    CONF_POWER_OFF_WATTS,
    CONF_POWER_ON_DEBOUNCE_S,
    CONF_POWER_ON_WATTS,
    CONF_POWER_SENSOR,
    CONF_SOURCE_NAME,
    CONF_STARTUP_VOLUME,
    CONF_STREAM_NAME,
    CONF_VOLUME_MODE,
    CONF_WAKE_ZONES,
    CONF_ZONE_ENTITIES,
    DEFAULT_CREATE_JOIN_SWITCHES,
    DEFAULT_IDLE_TIMEOUT_S,
    DEFAULT_MAX_VOLUME,
    DEFAULT_POWER_OFF_DEBOUNCE_S,
    DEFAULT_POWER_OFF_WATTS,
    DEFAULT_POWER_ON_DEBOUNCE_S,
    DEFAULT_POWER_ON_DELAY_S,
    DEFAULT_POWER_ON_WATTS,
    DEFAULT_STARTUP_VOLUME,
    DEFAULT_VOLUME_MODE,
    DOMAIN,
    PLATFORMS,
    SERVICE_UNJOIN,
    VOLUME_MODES,
)
from .coordinator import EntitySnapshot, StreamCoordinator, StreamSettings


class _HomeAssistantAdapter:
    """Thin adapter exposing HA state and service calls to StreamCoordinator."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    def get_state(self, entity_id: str) -> EntitySnapshot | None:
        state = self._hass.states.get(entity_id)
        if state is None:
            return None
        return EntitySnapshot(state=state.state, attributes=dict(state.attributes))

    async def call_service(self, domain: str, service: str, data: dict[str, Any]) -> None:
        # Run turn_on / select_source / volume_set in order so picky matrix amps
        # do not receive commands out of sequence.
        await self._hass.services.async_call(domain, service, data, blocking=True)


def _settings_from_entry(entry: ConfigEntry) -> StreamSettings:
    # OptionsFlow writes the full form into entry.options, so prefer it over
    # entry.data when set; otherwise cleared optional fields would resurrect.
    cfg = entry.options or entry.data
    raw_mode = str(cfg.get(CONF_VOLUME_MODE, DEFAULT_VOLUME_MODE))
    volume_mode = raw_mode if raw_mode in VOLUME_MODES else DEFAULT_VOLUME_MODE
    return StreamSettings(
        stream_name=str(entry.data[CONF_STREAM_NAME]),
        source_name=str(cfg[CONF_SOURCE_NAME]),
        zone_entities=tuple(cfg.get(CONF_ZONE_ENTITIES, ())),
        backing_player=str(cfg.get(CONF_BACKING_PLAYER) or ""),
        wake_zones=tuple(cfg.get(CONF_WAKE_ZONES, ())),
        idle_timeout_s=float(cfg.get(CONF_IDLE_TIMEOUT_S, DEFAULT_IDLE_TIMEOUT_S)),
        startup_volume=float(cfg.get(CONF_STARTUP_VOLUME, DEFAULT_STARTUP_VOLUME)),
        max_volume=float(cfg.get(CONF_MAX_VOLUME, DEFAULT_MAX_VOLUME)),
        volume_mode=volume_mode,
        create_join_switches=bool(
            cfg.get(CONF_CREATE_JOIN_SWITCHES, DEFAULT_CREATE_JOIN_SWITCHES)
        ),
        power_sensor=str(cfg.get(CONF_POWER_SENSOR) or ""),
        power_on_watts=float(cfg.get(CONF_POWER_ON_WATTS, DEFAULT_POWER_ON_WATTS)),
        power_off_watts=float(cfg.get(CONF_POWER_OFF_WATTS, DEFAULT_POWER_OFF_WATTS)),
        power_on_debounce_s=float(
            cfg.get(CONF_POWER_ON_DEBOUNCE_S, DEFAULT_POWER_ON_DEBOUNCE_S)
        ),
        power_off_debounce_s=float(
            cfg.get(CONF_POWER_OFF_DEBOUNCE_S, DEFAULT_POWER_OFF_DEBOUNCE_S)
        ),
        power_on_delay_s=DEFAULT_POWER_ON_DELAY_S,
    )


_UNJOIN_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_ids,
        vol.Required(ATTR_ZONES): cv.entity_ids,
    },
    extra=vol.ALLOW_EXTRA,
)


def _register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_UNJOIN):
        return

    async def _handle_unjoin(call: ServiceCall) -> None:
        registry = er.async_get(hass)
        zones: list[str] = call.data[ATTR_ZONES]
        for stream_entity_id in call.data["entity_id"]:
            ent = registry.async_get(stream_entity_id)
            if ent is None or not ent.config_entry_id:
                continue
            entry = hass.config_entries.async_get_entry(ent.config_entry_id)
            if entry is None or entry.domain != DOMAIN:
                continue
            coordinator: StreamCoordinator | None = getattr(entry, "runtime_data", None)
            if coordinator is not None:
                await coordinator.unjoin_zones(zones)

    hass.services.async_register(DOMAIN, SERVICE_UNJOIN, _handle_unjoin, schema=_UNJOIN_SCHEMA)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a Whole Home Audio stream entry."""
    settings = _settings_from_entry(entry)
    coordinator = StreamCoordinator(settings, _HomeAssistantAdapter(hass))
    entry.runtime_data = coordinator

    if settings.zone_entities:
        for zone_id in settings.zone_entities:
            coordinator.remember_zone_volume(zone_id)

        def _on_zone_change(event: Event) -> None:
            entity_id = event.data.get("entity_id")
            if isinstance(entity_id, str):
                coordinator.remember_zone_volume(entity_id)
            coordinator.notify()

        entry.async_on_unload(
            async_track_state_change_event(hass, list(settings.zone_entities), _on_zone_change)
        )

    if settings.backing_player:
        def _on_backing_change(event: Event) -> None:
            old_state = event.data.get("old_state")
            new_state = event.data.get("new_state")
            if new_state is None:
                return
            vol = new_state.attributes.get("volume_level")
            hass.async_create_task(
                coordinator.handle_backing_state(
                    old_state.state if old_state is not None else None,
                    new_state.state,
                    float(vol) if isinstance(vol, (int, float)) else None,
                )
            )

        entry.async_on_unload(
            async_track_state_change_event(hass, [settings.backing_player], _on_backing_change)
        )

    if settings.power_sensor:
        def _on_power_change(event: Event) -> None:
            new_state = event.data.get("new_state")
            if new_state is None:
                return
            hass.async_create_task(coordinator.handle_power_reading(new_state.state))

        entry.async_on_unload(
            async_track_state_change_event(hass, [settings.power_sensor], _on_power_change)
        )

    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    _register_services(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a Whole Home Audio stream entry."""
    coordinator: StreamCoordinator = entry.runtime_data
    await coordinator.shutdown()
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded and not [
        other
        for other in hass.config_entries.async_loaded_entries(DOMAIN)
        if other.entry_id != entry.entry_id
    ]:
        if hass.services.has_service(DOMAIN, SERVICE_UNJOIN):
            hass.services.async_remove(DOMAIN, SERVICE_UNJOIN)
    return unloaded


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
