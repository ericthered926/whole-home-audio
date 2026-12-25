"""Whole Home Audio integration setup and lifecycle."""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, ServiceCall
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.event import async_track_state_change_event

from .const import (
    ATTR_ZONES,
    CONF_AIRPLAY_HOST,
    CONF_BACKING_PLAYER,
    CONF_CREATE_JOIN_SWITCHES,
    CONF_DISPLAY_NAME,
    CONF_HUB_NAME,
    CONF_IDLE_TIMEOUT_S,
    CONF_MAX_VOLUME,
    CONF_POWER_OFF_DEBOUNCE_S,
    CONF_POWER_OFF_WATTS,
    CONF_POWER_ON_DEBOUNCE_S,
    CONF_POWER_ON_WATTS,
    CONF_POWER_SENSOR,
    CONF_SOURCE_CONFIGS,
    CONF_SOURCES,
    CONF_STARTUP_VOLUME,
    CONF_VOLUME_MODE,
    CONF_WAKE_ZONES,
    CONF_ZONE_ENTITIES,
    DEFAULT_AIRPLAY_POLL_S,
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
    INTEGRATION_NAME,
    PLATFORMS,
    SERVICE_UNJOIN,
    VOLUME_MODES,
    all_zones_off_unique_id,
    hub_device_identifier,
    join_switch_unique_id,
    source_device_identifier,
    stream_unique_id,
)
from .coordinator import (
    AudioHub,
    EntitySnapshot,
    HubSettings,
    StreamCoordinator,
    StreamSettings,
)


class _HomeAssistantAdapter:
    """Thin adapter exposing HA state and service calls to AudioHub."""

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


def _hub_settings_from_entry(entry: ConfigEntry) -> HubSettings:
    # OptionsFlow writes the full hub config into entry.options, so prefer it
    # over entry.data when set; otherwise cleared optional fields would resurrect.
    cfg = entry.options or entry.data
    hub_name = str(entry.data.get(CONF_HUB_NAME) or entry.title or INTEGRATION_NAME)
    zone_entities = tuple(cfg.get(CONF_ZONE_ENTITIES, ()))
    raw_mode = str(cfg.get(CONF_VOLUME_MODE, DEFAULT_VOLUME_MODE))
    volume_mode = raw_mode if raw_mode in VOLUME_MODES else DEFAULT_VOLUME_MODE
    default_idle_timeout_s = float(cfg.get(CONF_IDLE_TIMEOUT_S, DEFAULT_IDLE_TIMEOUT_S))
    startup_volume = float(cfg.get(CONF_STARTUP_VOLUME, DEFAULT_STARTUP_VOLUME))
    max_volume = float(cfg.get(CONF_MAX_VOLUME, DEFAULT_MAX_VOLUME))
    create_join_switches = bool(
        cfg.get(CONF_CREATE_JOIN_SWITCHES, DEFAULT_CREATE_JOIN_SWITCHES)
    )

    source_configs: dict[str, dict[str, Any]] = cfg.get(CONF_SOURCE_CONFIGS) or {}
    streams: list[StreamSettings] = []
    for raw_source in cfg.get(CONF_SOURCES, ()):
        source_name = str(raw_source).strip()
        if not source_name:
            continue
        sc = source_configs.get(source_name) or {}
        display_name = str(sc.get(CONF_DISPLAY_NAME) or "").strip() or source_name
        wake_zones = tuple(z for z in sc.get(CONF_WAKE_ZONES, ()) if z in zone_entities)
        raw_idle = sc.get(CONF_IDLE_TIMEOUT_S)
        idle_timeout_s = (
            float(raw_idle) if raw_idle is not None else default_idle_timeout_s
        )
        streams.append(
            StreamSettings(
                stream_name=display_name,
                source_name=source_name,
                zone_entities=zone_entities,
                backing_player=str(sc.get(CONF_BACKING_PLAYER) or ""),
                airplay_host=str(sc.get(CONF_AIRPLAY_HOST) or ""),
                airplay_poll_s=DEFAULT_AIRPLAY_POLL_S,
                wake_zones=wake_zones,
                idle_timeout_s=idle_timeout_s,
                startup_volume=startup_volume,
                max_volume=max_volume,
                volume_mode=volume_mode,
                create_join_switches=create_join_switches,
                power_sensor=str(sc.get(CONF_POWER_SENSOR) or ""),
                power_on_watts=float(sc.get(CONF_POWER_ON_WATTS, DEFAULT_POWER_ON_WATTS)),
                power_off_watts=float(
                    sc.get(CONF_POWER_OFF_WATTS, DEFAULT_POWER_OFF_WATTS)
                ),
                power_on_debounce_s=float(
                    sc.get(CONF_POWER_ON_DEBOUNCE_S, DEFAULT_POWER_ON_DEBOUNCE_S)
                ),
                power_off_debounce_s=float(
                    sc.get(CONF_POWER_OFF_DEBOUNCE_S, DEFAULT_POWER_OFF_DEBOUNCE_S)
                ),
                power_on_delay_s=DEFAULT_POWER_ON_DELAY_S,
            )
        )

    return HubSettings(
        hub_name=hub_name,
        zone_entities=zone_entities,
        streams=tuple(streams),
    )


def _prune_stale_registry_entries(
    hass: HomeAssistant, entry: ConfigEntry, hub_settings: HubSettings
) -> None:
    """Remove orphaned entities and devices after sources/zones are removed."""
    expected_unique_ids: set[str] = {all_zones_off_unique_id(entry.entry_id)}
    expected_device_ids: set[tuple[str, str]] = {hub_device_identifier(entry.entry_id)}

    for stream in hub_settings.streams:
        expected_device_ids.add(
            source_device_identifier(entry.entry_id, stream.source_name)
        )
        expected_unique_ids.add(stream_unique_id(entry.entry_id, stream.source_name))
        if stream.create_join_switches:
            for zone_id in stream.zone_entities:
                expected_unique_ids.add(
                    join_switch_unique_id(entry.entry_id, stream.source_name, zone_id)
                )

    ent_reg = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if ent.unique_id not in expected_unique_ids:
            ent_reg.async_remove(ent.entity_id)

    dev_reg = dr.async_get(hass)
    for dev in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
        if not (dev.identifiers & expected_device_ids):
            dev_reg.async_remove_device(dev.id)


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
        for target_entity_id in call.data["entity_id"]:
            ent = registry.async_get(target_entity_id)
            if ent is None or not ent.config_entry_id:
                continue
            entry = hass.config_entries.async_get_entry(ent.config_entry_id)
            if entry is None or entry.domain != DOMAIN:
                continue
            hub: AudioHub | None = getattr(entry, "runtime_data", None)
            if hub is None:
                continue
            for coord in hub.all_streams():
                if stream_unique_id(entry.entry_id, coord.settings.source_name) == ent.unique_id:
                    await coord.unjoin_zones(zones)
                    break

    hass.services.async_register(
        DOMAIN, SERVICE_UNJOIN, _handle_unjoin, schema=_UNJOIN_SCHEMA
    )


def _attach_stream_listeners(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: StreamCoordinator
) -> None:
    """Attach optional backing-player and power-sensor listeners for one source."""
    if coordinator.settings.backing_player:
        def _on_backing_change(event: Event) -> None:
            old_state = event.data.get("old_state")
            new_state = event.data.get("new_state")
            if new_state is None:
                return
            vol_level = new_state.attributes.get("volume_level")
            hass.async_create_task(
                coordinator.handle_backing_state(
                    old_state.state if old_state is not None else None,
                    new_state.state,
                    float(vol_level) if isinstance(vol_level, (int, float)) else None,
                )
            )

        entry.async_on_unload(
            async_track_state_change_event(
                hass, [coordinator.settings.backing_player], _on_backing_change
            )
        )

    if coordinator.settings.power_sensor:
        def _on_power_change(event: Event) -> None:
            new_state = event.data.get("new_state")
            if new_state is None:
                return
            hass.async_create_task(coordinator.handle_power_reading(new_state.state))

        entry.async_on_unload(
            async_track_state_change_event(
                hass, [coordinator.settings.power_sensor], _on_power_change
            )
        )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a Whole Home Audio multi-zone hub entry."""
    hub_settings = _hub_settings_from_entry(entry)
    hub = AudioHub(hub_settings, _HomeAssistantAdapter(hass))
    entry.runtime_data = hub

    # Register the parent hub device before platforms create via_device children.
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={hub_device_identifier(entry.entry_id)},
        name=hub_settings.hub_name,
        manufacturer=INTEGRATION_NAME,
        model="Multi-Zone Audio Hub",
    )
    _prune_stale_registry_entries(hass, entry, hub_settings)

    if hub_settings.zone_entities:
        for zone_id in hub_settings.zone_entities:
            hub.remember_zone_volume(zone_id)

        def _on_zone_change(event: Event) -> None:
            hub.on_zone_change(event.data.get("entity_id"))

        entry.async_on_unload(
            async_track_state_change_event(
                hass, list(hub_settings.zone_entities), _on_zone_change
            )
        )

    for coord in hub.all_streams():
        _attach_stream_listeners(hass, entry, coord)

    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    _register_services(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    hub.start_monitors()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a Whole Home Audio hub entry."""
    hub: AudioHub = entry.runtime_data
    await hub.shutdown()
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
