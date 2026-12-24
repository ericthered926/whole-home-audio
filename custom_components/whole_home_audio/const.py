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

# Config / options keys
CONF_STREAM_NAME = "stream_name"
CONF_SOURCE_NAME = "source_name"
CONF_AMP_INTEGRATION = "amp_integration"
CONF_ZONE_ENTITIES = "zone_entities"
CONF_BACKING_PLAYER = "backing_player"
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

# Volume sync modes for a stream's active/joined zones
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
DEFAULT_CREATE_JOIN_SWITCHES = True
DEFAULT_POWER_ON_WATTS = 5.0
DEFAULT_POWER_OFF_WATTS = 1.0
DEFAULT_POWER_ON_DEBOUNCE_S = 10.0
DEFAULT_POWER_OFF_DEBOUNCE_S = 60.0
DEFAULT_POWER_ON_DELAY_S = 0.25

SERVICE_UNJOIN = "unjoin"
ATTR_ZONES = "zones"

PLATFORMS: tuple[str, ...] = ("media_player", "switch", "button")
