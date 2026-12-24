"""Config and options flows for Whole Home Audio."""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, selector

from .const import (
    CONF_AMP_INTEGRATION,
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
    DEFAULT_POWER_ON_WATTS,
    DEFAULT_STARTUP_VOLUME,
    DEFAULT_VOLUME_MODE,
    DOMAIN,
    VOLUME_MODE_INDEPENDENT,
    VOLUME_MODE_RELATIVE,
    VOLUME_MODE_SYNC,
)


def _amp_integrations(hass: HomeAssistant) -> list[str]:
    """Return integration domains exposing at least one enabled media_player."""
    registry = er.async_get(hass)
    domains = {
        ent.platform
        for ent in registry.entities.values()
        if ent.domain == "media_player" and ent.platform != DOMAIN and ent.disabled_by is None
    }
    return sorted(domains)


def _zones_for_integration(hass: HomeAssistant, platform: str) -> list[str]:
    registry = er.async_get(hass)
    return sorted(
        ent.entity_id
        for ent in registry.entities.values()
        if ent.domain == "media_player" and ent.platform == platform and ent.disabled_by is None
    )


def _sources_for_zones(hass: HomeAssistant, zone_entities: list[str]) -> list[str]:
    """Collect unique source names from the selected zones' source_list attributes."""
    sources: list[str] = []
    seen: set[str] = set()
    for entity_id in zone_entities:
        state = hass.states.get(entity_id)
        if state is None:
            continue
        for src in state.attributes.get("source_list") or ():
            src_s = str(src)
            if src_s not in seen:
                seen.add(src_s)
                sources.append(src_s)
    return sources


def _optional_entity(
    key: str, current: Any, domain: str
) -> tuple[vol.Optional, selector.EntitySelector]:
    """Build an optional EntitySelector without passing an invalid '' default."""
    value = current or None
    marker = (
        vol.Optional(key, description={"suggested_value": value})
        if value
        else vol.Optional(key)
    )
    return marker, selector.EntitySelector(
        selector.EntitySelectorConfig(domain=domain, multiple=False)
    )


def _user_schema(hass: HomeAssistant, defaults: dict[str, Any]) -> vol.Schema:
    fields: dict[Any, Any] = {
        vol.Required(CONF_STREAM_NAME, default=defaults.get(CONF_STREAM_NAME, "")): (
            selector.TextSelector()
        ),
    }
    integrations = _amp_integrations(hass)
    if integrations:
        current = defaults.get(CONF_AMP_INTEGRATION) or None
        marker = (
            vol.Optional(CONF_AMP_INTEGRATION, description={"suggested_value": current})
            if current
            else vol.Optional(CONF_AMP_INTEGRATION)
        )
        fields[marker] = selector.SelectSelector(
            selector.SelectSelectorConfig(options=integrations, mode="dropdown")
        )
    return vol.Schema(fields)


def _stream_schema(
    defaults: dict[str, Any],
    source_options: list[str],
) -> vol.Schema:
    backing_key, backing_sel = _optional_entity(
        CONF_BACKING_PLAYER, defaults.get(CONF_BACKING_PLAYER), "media_player"
    )
    power_key, power_sel = _optional_entity(
        CONF_POWER_SENSOR, defaults.get(CONF_POWER_SENSOR), "sensor"
    )
    source_default = defaults.get(CONF_SOURCE_NAME) or None
    source_key: Any = (
        vol.Required(CONF_SOURCE_NAME, description={"suggested_value": source_default})
        if source_default
        else vol.Required(CONF_SOURCE_NAME)
    )
    source_selector: Any = (
        selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=source_options,
                custom_value=True,
                mode="dropdown",
            )
        )
        if source_options
        else selector.TextSelector()
    )
    return vol.Schema(
        {
            vol.Required(
                CONF_ZONE_ENTITIES, default=defaults.get(CONF_ZONE_ENTITIES, [])
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="media_player", multiple=True)
            ),
            source_key: source_selector,
            backing_key: backing_sel,
            vol.Optional(
                CONF_WAKE_ZONES, default=defaults.get(CONF_WAKE_ZONES, [])
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="media_player", multiple=True)
            ),
            vol.Optional(
                CONF_IDLE_TIMEOUT_S,
                default=defaults.get(CONF_IDLE_TIMEOUT_S, DEFAULT_IDLE_TIMEOUT_S),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(min=0, max=7200, step=15, mode="box")
            ),
            vol.Optional(
                CONF_STARTUP_VOLUME,
                default=defaults.get(CONF_STARTUP_VOLUME, DEFAULT_STARTUP_VOLUME),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(min=0, max=1, step=0.05, mode="slider")
            ),
            vol.Optional(
                CONF_MAX_VOLUME,
                default=defaults.get(CONF_MAX_VOLUME, DEFAULT_MAX_VOLUME),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(min=0.05, max=1, step=0.05, mode="slider")
            ),
            vol.Optional(
                CONF_VOLUME_MODE,
                default=defaults.get(CONF_VOLUME_MODE, DEFAULT_VOLUME_MODE),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[
                        {
                            "value": VOLUME_MODE_RELATIVE,
                            "label": "Relative (keep room balance, shift by same amount)",
                        },
                        {
                            "value": VOLUME_MODE_SYNC,
                            "label": "Sync (set all joined rooms to the same volume)",
                        },
                        {
                            "value": VOLUME_MODE_INDEPENDENT,
                            "label": "Independent (control each room separately)",
                        },
                    ],
                    mode="dropdown",
                )
            ),
            vol.Optional(
                CONF_CREATE_JOIN_SWITCHES,
                default=defaults.get(CONF_CREATE_JOIN_SWITCHES, DEFAULT_CREATE_JOIN_SWITCHES),
            ): selector.BooleanSelector(),
            power_key: power_sel,
        }
    )


def _power_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(
                CONF_POWER_ON_WATTS,
                default=defaults.get(CONF_POWER_ON_WATTS, DEFAULT_POWER_ON_WATTS),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(min=0, max=500, step=0.5, mode="box")
            ),
            vol.Optional(
                CONF_POWER_OFF_WATTS,
                default=defaults.get(CONF_POWER_OFF_WATTS, DEFAULT_POWER_OFF_WATTS),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(min=0, max=500, step=0.5, mode="box")
            ),
            vol.Optional(
                CONF_POWER_ON_DEBOUNCE_S,
                default=defaults.get(CONF_POWER_ON_DEBOUNCE_S, DEFAULT_POWER_ON_DEBOUNCE_S),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(min=0, max=600, step=1, mode="box")
            ),
            vol.Optional(
                CONF_POWER_OFF_DEBOUNCE_S,
                default=defaults.get(CONF_POWER_OFF_DEBOUNCE_S, DEFAULT_POWER_OFF_DEBOUNCE_S),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(min=0, max=1800, step=5, mode="box")
            ),
        }
    )


def _validate_stream(user_input: dict[str, Any]) -> dict[str, str]:
    zones = set(user_input.get(CONF_ZONE_ENTITIES) or [])
    if not zones:
        return {"base": "no_zones"}
    backing = user_input.get(CONF_BACKING_PLAYER)
    if backing and backing in zones:
        return {"base": "backing_in_zones"}
    wake = set(user_input.get(CONF_WAKE_ZONES) or [])
    if not wake.issubset(zones):
        return {"base": "invalid_wake_zones"}
    return {}


def _validate_power(user_input: dict[str, Any]) -> dict[str, str]:
    on_w = float(user_input.get(CONF_POWER_ON_WATTS, DEFAULT_POWER_ON_WATTS))
    off_w = float(user_input.get(CONF_POWER_OFF_WATTS, DEFAULT_POWER_OFF_WATTS))
    if off_w >= on_w:
        return {"base": "invalid_power_thresholds"}
    return {}


class WholeHomeAudioConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Multi-step UI config flow for adding a shared audio stream."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            name = str(user_input.get(CONF_STREAM_NAME, "")).strip()
            if not name:
                errors["base"] = "empty_name"
            else:
                await self.async_set_unique_id(name.lower())
                self._abort_if_unique_id_configured()
                self._data = {CONF_STREAM_NAME: name}
                amp = user_input.get(CONF_AMP_INTEGRATION)
                if amp:
                    self._data[CONF_AMP_INTEGRATION] = str(amp)
                    self._data[CONF_ZONE_ENTITIES] = _zones_for_integration(self.hass, str(amp))
                return await self.async_step_stream()
        return self.async_show_form(
            step_id="user",
            data_schema=_user_schema(self.hass, user_input or {}),
            errors=errors,
        )

    async def async_step_stream(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_stream(user_input)
            if not errors:
                self._data.update(user_input)
                if user_input.get(CONF_POWER_SENSOR):
                    return await self.async_step_power()
                return self.async_create_entry(title=self._data[CONF_STREAM_NAME], data=self._data)
            defaults = {**self._data, **user_input}
        else:
            defaults = dict(self._data)
        sources = _sources_for_zones(self.hass, list(defaults.get(CONF_ZONE_ENTITIES, [])))
        return self.async_show_form(
            step_id="stream",
            data_schema=_stream_schema(defaults, sources),
            errors=errors,
        )

    async def async_step_power(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_power(user_input)
            if not errors:
                self._data.update(user_input)
                return self.async_create_entry(title=self._data[CONF_STREAM_NAME], data=self._data)
            defaults = {**self._data, **user_input}
        else:
            defaults = self._data
        return self.async_show_form(
            step_id="power",
            data_schema=_power_schema(defaults),
            errors=errors,
        )

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return WholeHomeAudioOptionsFlow()


class WholeHomeAudioOptionsFlow(config_entries.OptionsFlow):
    """UI options flow for editing an existing audio stream."""

    def __init__(self) -> None:
        self._pending: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        existing = self.config_entry.options or self.config_entry.data
        if user_input is not None:
            errors = _validate_stream(user_input)
            if not errors:
                self._pending = dict(user_input)
                if user_input.get(CONF_POWER_SENSOR):
                    return await self.async_step_power()
                return self.async_create_entry(title="", data=self._pending)
            defaults = user_input
        else:
            defaults = dict(existing)
        sources = _sources_for_zones(self.hass, list(defaults.get(CONF_ZONE_ENTITIES, [])))
        return self.async_show_form(
            step_id="init",
            data_schema=_stream_schema(defaults, sources),
            errors=errors,
        )

    async def async_step_power(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        existing = self.config_entry.options or self.config_entry.data
        if user_input is not None:
            errors = _validate_power(user_input)
            if not errors:
                self._pending.update(user_input)
                return self.async_create_entry(title="", data=self._pending)
            defaults = user_input
        else:
            defaults = existing
        return self.async_show_form(
            step_id="power",
            data_schema=_power_schema(defaults),
            errors=errors,
        )
