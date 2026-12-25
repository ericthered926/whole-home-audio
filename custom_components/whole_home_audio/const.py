"""Constants for the Whole Home Audio integration.

To rename this integration later, update:
  1. The folder name: custom_components/<domain>/
  2. manifest.json: "domain" and "name"
  3. const.py: DOMAIN and INTEGRATION_NAME (this file)
  4. hacs.json: "name" (plus strings.json / translations/en.json titles and
     services.yaml integration selector)
"""
from __future__ import annotations

DOMAIN = "whole_home_audio"
INTEGRATION_NAME = "Whole Home Audio"

# Config / options keys (amp-first hub + per-source overrides)
CONF_HUB_NAME = "hub_name"
CONF_AMP_INTEGRATION = "amp_integration"
CONF_ZONE_ENTITIES = "zone_entities"
CONF_SOURCES = "sources"
CONF_SOURCES_TEXT = "sources_text"
CONF_SOURCE_CONFIGS = "source_configs"
CONF_ROOM_GROUPS = "room_groups"
CONF_PRESETS = "presets"

# Per-room-group config keys
CONF_GROUP_ID = "group_id"
CONF_GROUP_NAME = "group_name"

# Per-preset switch config keys
CONF_PRESET_ID = "preset_id"
CONF_PRESET_NAME = "preset_name"
CONF_PRESET_VOLUME = "preset_volume"
CONF_PRESET_EXCLUSIVE = "preset_exclusive"

# Per-source config keys (and shared defaults where applicable)
CONF_SOURCE_NAME = "source_name"
CONF_DISPLAY_NAME = "display_name"
CONF_BACKING_PLAYER = "backing_player"
CONF_AIRPLAY_HOST = "airplay_host"
CONF_WAKE_ZONES = "wake_zones"
CONF_IDLE_TIMEOUT_S = "idle_timeout_s"
CONF_STARTUP_VOLUME = "startup_volume"
CONF_MAX_VOLUME = "max_volume"
CONF_VOLUME_MODE = "volume_mode"
CONF_CREATE_JOIN_SWITCHES = "create_join_switches"
CONF_POWER_SENSOR = "power_sensor"
CONF_POWER_ON_WATTS = "power_on_watts"
CONF_POWER_OFF_WATTS = "power_off_watts"
CONF_POWER_ON_DEBOUNCE_S = "power_on_debounce_s"
CONF_POWER_OFF_DEBOUNCE_S = "power_off_debounce_s"

# Volume sync modes for a source's active/joined zones
VOLUME_MODE_RELATIVE = "relative"        # shift all joined zones by the same delta
VOLUME_MODE_SYNC = "sync"                # flatten all joined zones to the same level
VOLUME_MODE_INDEPENDENT = "independent"  # leave each zone's volume untouched
VOLUME_MODES: tuple[str, ...] = (
    VOLUME_MODE_RELATIVE,
    VOLUME_MODE_SYNC,
    VOLUME_MODE_INDEPENDENT,
)

# Defaults
DEFAULT_IDLE_TIMEOUT_S = 900.0
DEFAULT_STARTUP_VOLUME = 0.35
DEFAULT_MAX_VOLUME = 1.0
DEFAULT_VOLUME_MODE = VOLUME_MODE_RELATIVE
DEFAULT_CREATE_JOIN_SWITCHES = False
DEFAULT_POWER_ON_WATTS = 5.0
DEFAULT_POWER_OFF_WATTS = 1.0
DEFAULT_POWER_ON_DEBOUNCE_S = 10.0
DEFAULT_POWER_OFF_DEBOUNCE_S = 60.0
DEFAULT_POWER_ON_DELAY_S = 0.25
DEFAULT_AIRPLAY_POLL_S = 3.0

SERVICE_UNJOIN = "unjoin"
ATTR_ZONES = "zones"

PLATFORMS: tuple[str, ...] = ("media_player", "switch", "button")


def hub_device_identifier(entry_id: str) -> tuple[str, str]:
    """Return the DeviceInfo identifier for the amp hub device."""
    return (DOMAIN, entry_id)


def source_device_identifier(entry_id: str, source_name: str) -> tuple[str, str]:
    """Return the DeviceInfo identifier for one source device under a hub."""
    return (DOMAIN, f"{entry_id}::{source_name}")


def stream_unique_id(entry_id: str, source_name: str) -> str:
    """Return the unique_id for a source's grouped media_player entity."""
    return f"{entry_id}::{source_name}::stream"


def join_switch_unique_id(entry_id: str, source_name: str, zone_entity_id: str) -> str:
    """Return the unique_id for a source/zone join switch entity."""
    return f"{entry_id}::{source_name}::join::{zone_entity_id}"


def all_zones_off_unique_id(entry_id: str) -> str:
    """Return the unique_id for the hub-level All Zones Off button entity."""
    return f"{entry_id}::all_zones_off"


def preset_switch_unique_id(entry_id: str, preset_id: str) -> str:
    """Return the unique_id for a hub-level opt-in room/group + source switch."""
    return f"{entry_id}::preset_switch::{preset_id}"
