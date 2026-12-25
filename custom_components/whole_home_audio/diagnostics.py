"""Diagnostics support for Whole Home Audio."""
from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .coordinator import AudioHub


def _entity_snapshot(hass: HomeAssistant, entity_id: str) -> dict[str, Any] | None:
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None:
        return None
    attrs = state.attributes
    return {
        "entity_id": entity_id,
        "state": state.state,
        "source": attrs.get("source"),
        "source_list": attrs.get("source_list"),
        "volume_level": attrs.get("volume_level"),
        "is_volume_muted": attrs.get("is_volume_muted"),
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a Whole Home Audio hub config entry."""
    runtime = getattr(entry, "runtime_data", None)
    hub: AudioHub | None = getattr(runtime, "hub", None)

    data: dict[str, Any] = {
        "entry": {
            "entry_id": entry.entry_id,
            "title": entry.title,
            "version": entry.version,
            "data": dict(entry.data),
            "options": dict(entry.options),
        },
    }
    if hub is None:
        data["hub"] = None
        return data

    data["hub"] = {
        "hub_name": hub.settings.hub_name,
        "zone_entities": list(hub.settings.zone_entities),
        "remembered_volumes": hub.zone_volumes(),
        "room_groups": [
            {
                "group_id": g.group_id,
                "name": g.name,
                "zone_entities": list(g.zone_entities),
            }
            for g in hub.all_room_groups()
        ],
        "preset_switches": [
            {
                "preset_id": p.preset_id,
                "name": p.name,
                "source_name": p.source_name,
                "group_id": p.group_id or None,
                "zone_entities": list(p.zone_entities),
                "is_active": hub.is_preset_active(p.preset_id),
                "active_zones": hub.preset_active_zones(p.preset_id),
                "volume": p.volume,
                "exclusive": p.exclusive,
            }
            for p in hub.all_presets()
        ],
    }
    data["zones"] = {
        zone_id: _entity_snapshot(hass, zone_id)
        for zone_id in hub.settings.zone_entities
    }
    data["sources"] = {
        coord.settings.source_name: {
            "display_name": coord.settings.stream_name,
            "source_name": coord.settings.source_name,
            "active_zones": coord.active_zones(),
            "master_volume": coord.master_volume(),
            "is_muted": coord.is_muted(),
            "volume_mode": coord.settings.volume_mode,
            "startup_volume": coord.settings.startup_volume,
            "max_volume": coord.settings.max_volume,
            "idle_timeout_s": coord.settings.idle_timeout_s,
            "idle_timer_active": bool(
                coord._idle_task is not None and not coord._idle_task.done()
            ),
            "wake_zones": list(coord.settings.wake_zones),
            "backing_player": coord.settings.backing_player or None,
            "backing_state": _entity_snapshot(hass, coord.settings.backing_player),
            "airplay_host": coord.settings.airplay_host or None,
            "airplay_active": coord.airplay_active,
            "airplay_failures": coord._airplay_failures,
            "power_sensor": coord.settings.power_sensor or None,
            "plug_state": coord._plug_state,
            "plug_applied": coord._plug_applied,
            "mixer_levels": coord.mixer.levels,
        }
        for coord in hub.all_streams()
    }
    return data
