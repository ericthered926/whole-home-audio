"""Amp-first config and options flows for Whole Home Audio."""
from __future__ import annotations

import copy
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, selector

from .airplay import parse_airplay_host
from .const import (
    CONF_AIRPLAY_HOST,
    CONF_AMP_INTEGRATION,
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
    CONF_SOURCE_NAME,
    CONF_SOURCES,
    CONF_SOURCES_TEXT,
    CONF_STARTUP_VOLUME,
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
    INTEGRATION_NAME,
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
            src_s = str(src).strip()
            if src_s and src_s not in seen:
                seen.add(src_s)
                sources.append(src_s)
    return sources


def _merge_source_options(discovered: list[str], existing: list[str]) -> list[str]:
    """Ensure previously selected sources remain selectable even if amp is offline."""
    out = list(discovered)
    seen = set(out)
    for src in existing:
        src_s = str(src).strip()
        if src_s and src_s not in seen:
            seen.add(src_s)
            out.append(src_s)
    return out


def _parse_sources_text(raw: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for part in str(raw or "").split(","):
        cleaned = part.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def _source_tags(sc: dict[str, Any]) -> list[str]:
    tags: list[str] = []
    if sc.get(CONF_BACKING_PLAYER):
        tags.append(f"backing: {sc[CONF_BACKING_PLAYER]}")
    if sc.get(CONF_AIRPLAY_HOST):
        tags.append(f"airplay: {sc[CONF_AIRPLAY_HOST]}")
    if sc.get(CONF_WAKE_ZONES):
        count = len(sc[CONF_WAKE_ZONES])
        tags.append(f"{count} auto-wake")
    if sc.get(CONF_POWER_SENSOR):
        tags.append("power sensor")
    return tags


def _source_label(source_name: str, sc: dict[str, Any]) -> str:
    display = str(sc.get(CONF_DISPLAY_NAME) or "").strip()
    base = f"{source_name} → {display}" if display and display != source_name else source_name
    tags = _source_tags(sc)
    return f"{base} ({', '.join(tags)})" if tags else base


def _source_summary(sources: list[str], source_configs: dict[str, dict[str, Any]]) -> str:
    return ", ".join(_source_label(src, source_configs.get(src) or {}) for src in sources)


def _optional_entity(
    key: str,
    current: Any,
    domain: str,
    *,
    include_entities: list[str] | None = None,
    exclude_entities: list[str] | None = None,
) -> tuple[vol.Optional, selector.EntitySelector]:
    """Build an optional EntitySelector without passing an invalid '' default."""
    value = current or None
    marker = (
        vol.Optional(key, description={"suggested_value": value})
        if value
        else vol.Optional(key)
    )
    cfg_kwargs: dict[str, Any] = {"domain": domain, "multiple": False}
    if include_entities:
        cfg_kwargs["include_entities"] = include_entities
    if exclude_entities:
        cfg_kwargs["exclude_entities"] = exclude_entities
    return marker, selector.EntitySelector(selector.EntitySelectorConfig(**cfg_kwargs))


def _optional_text(key: str, current: Any) -> tuple[vol.Optional, selector.TextSelector]:
    value = str(current or "").strip() or None
    marker = (
        vol.Optional(key, description={"suggested_value": value})
        if value
        else vol.Optional(key)
    )
    return marker, selector.TextSelector()


def _user_schema(hass: HomeAssistant, defaults: dict[str, Any]) -> vol.Schema:
    fields: dict[Any, Any] = {}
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
    name_key, name_sel = _optional_text(CONF_HUB_NAME, defaults.get(CONF_HUB_NAME))
    fields[name_key] = name_sel
    return vol.Schema(fields)


def _zones_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_ZONE_ENTITIES, default=defaults.get(CONF_ZONE_ENTITIES, [])
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="media_player", multiple=True)
            ),
        }
    )


def _setup_schema(
    defaults: dict[str, Any],
    source_options: list[str],
) -> vol.Schema:
    fields: dict[Any, Any] = {
        vol.Required(
            CONF_ZONE_ENTITIES, default=defaults.get(CONF_ZONE_ENTITIES, [])
        ): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="media_player", multiple=True)
        ),
    }
    if source_options:
        default_sources = [
            s for s in defaults.get(CONF_SOURCES, source_options) if s in source_options
        ]
        fields[vol.Required(CONF_SOURCES, default=default_sources)] = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=source_options,
                multiple=True,
                mode="list",
            )
        )
    else:
        fields[
            vol.Required(
                CONF_SOURCES_TEXT,
                default=defaults.get(
                    CONF_SOURCES_TEXT,
                    ", ".join(defaults.get(CONF_SOURCES, [])),
                ),
            )
        ] = selector.TextSelector()

    fields.update(
        {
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
                default=defaults.get(
                    CONF_CREATE_JOIN_SWITCHES, DEFAULT_CREATE_JOIN_SWITCHES
                ),
            ): selector.BooleanSelector(),
        }
    )
    return vol.Schema(fields)


def _select_source_schema(
    sources: list[str], source_configs: dict[str, dict[str, Any]]
) -> vol.Schema:
    options = [
        {"value": src, "label": _source_label(src, source_configs.get(src) or {})}
        for src in sources
    ]
    return vol.Schema(
        {
            vol.Required(CONF_SOURCE_NAME, default=sources[0]): selector.SelectSelector(
                selector.SelectSelectorConfig(options=options, mode="dropdown")
            ),
        }
    )


def _source_settings_schema(
    current_cfg: dict[str, Any],
    zone_entities: list[str],
) -> vol.Schema:
    display_key, display_sel = _optional_text(
        CONF_DISPLAY_NAME, current_cfg.get(CONF_DISPLAY_NAME)
    )
    backing_key, backing_sel = _optional_entity(
        CONF_BACKING_PLAYER,
        current_cfg.get(CONF_BACKING_PLAYER),
        "media_player",
        exclude_entities=zone_entities,
    )
    airplay_key, airplay_sel = _optional_text(
        CONF_AIRPLAY_HOST, current_cfg.get(CONF_AIRPLAY_HOST)
    )
    power_key, power_sel = _optional_entity(
        CONF_POWER_SENSOR,
        current_cfg.get(CONF_POWER_SENSOR),
        "sensor",
    )
    wake_default = [z for z in current_cfg.get(CONF_WAKE_ZONES, []) if z in zone_entities]
    wake_cfg_kwargs: dict[str, Any] = {"domain": "media_player", "multiple": True}
    if zone_entities:
        wake_cfg_kwargs["include_entities"] = zone_entities

    idle_override = current_cfg.get(CONF_IDLE_TIMEOUT_S)
    idle_key: Any = (
        vol.Optional(CONF_IDLE_TIMEOUT_S, description={"suggested_value": idle_override})
        if idle_override is not None
        else vol.Optional(CONF_IDLE_TIMEOUT_S)
    )

    return vol.Schema(
        {
            display_key: display_sel,
            backing_key: backing_sel,
            airplay_key: airplay_sel,
            vol.Optional(
                CONF_WAKE_ZONES, default=wake_default
            ): selector.EntitySelector(selector.EntitySelectorConfig(**wake_cfg_kwargs)),
            idle_key: selector.NumberSelector(
                selector.NumberSelectorConfig(min=0, max=7200, step=15, mode="box")
            ),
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


def _extract_and_validate_setup(
    user_input: dict[str, Any], has_source_options: bool
) -> tuple[dict[str, str], list[str]]:
    zones = list(user_input.get(CONF_ZONE_ENTITIES) or [])
    if not zones:
        return {"base": "no_zones"}, []
    if has_source_options:
        sources = [str(s).strip() for s in user_input.get(CONF_SOURCES) or [] if str(s).strip()]
    else:
        sources = _parse_sources_text(user_input.get(CONF_SOURCES_TEXT, ""))
    if not sources:
        return {"base": "no_sources"}, []
    return {}, sources


def _validate_source_settings(
    source_name: str,
    user_input: dict[str, Any],
    zone_entities: list[str],
    all_sources: list[str],
    all_source_configs: dict[str, dict[str, Any]],
) -> dict[str, str]:
    zones = set(zone_entities)
    backing = user_input.get(CONF_BACKING_PLAYER)
    if backing and backing in zones:
        return {"base": "backing_in_zones"}
    airplay_host = str(user_input.get(CONF_AIRPLAY_HOST) or "").strip()
    if airplay_host:
        try:
            parse_airplay_host(airplay_host)
        except ValueError:
            return {"base": "invalid_airplay_host"}
    wake = set(user_input.get(CONF_WAKE_ZONES) or [])
    if not wake.issubset(zones):
        return {"base": "invalid_wake_zones"}

    effective_name = str(user_input.get(CONF_DISPLAY_NAME) or "").strip() or source_name
    for other in all_sources:
        if other == source_name:
            continue
        other_cfg = all_source_configs.get(other) or {}
        other_name = str(other_cfg.get(CONF_DISPLAY_NAME) or "").strip() or other
        if other_name.lower() == effective_name.lower():
            return {"base": "duplicate_display_name"}
    return {}


def _clean_source_settings(user_input: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        CONF_WAKE_ZONES: list(user_input.get(CONF_WAKE_ZONES) or []),
    }
    display = str(user_input.get(CONF_DISPLAY_NAME) or "").strip()
    if display:
        out[CONF_DISPLAY_NAME] = display
    backing = str(user_input.get(CONF_BACKING_PLAYER) or "").strip()
    if backing:
        out[CONF_BACKING_PLAYER] = backing
    airplay_host = str(user_input.get(CONF_AIRPLAY_HOST) or "").strip()
    if airplay_host:
        out[CONF_AIRPLAY_HOST] = airplay_host
    raw_idle = user_input.get(CONF_IDLE_TIMEOUT_S)
    if raw_idle is not None and raw_idle != "":
        out[CONF_IDLE_TIMEOUT_S] = float(raw_idle)
    power_sensor = str(user_input.get(CONF_POWER_SENSOR) or "").strip()
    if power_sensor:
        out[CONF_POWER_SENSOR] = power_sensor
    return out


def _validate_power(user_input: dict[str, Any]) -> dict[str, str]:
    on_w = float(user_input.get(CONF_POWER_ON_WATTS, DEFAULT_POWER_ON_WATTS))
    off_w = float(user_input.get(CONF_POWER_OFF_WATTS, DEFAULT_POWER_OFF_WATTS))
    if off_w >= on_w:
        return {"base": "invalid_power_thresholds"}
    return {}


class WholeHomeAudioConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Amp-first UI config flow for adding a multi-zone audio hub."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._editing_source: str = ""
        self._pending_source_cfg: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            amp = str(user_input.get(CONF_AMP_INTEGRATION) or "").strip()
            custom_name = str(user_input.get(CONF_HUB_NAME) or "").strip()
            if custom_name:
                hub_name = custom_name
            elif amp:
                hub_name = amp.replace("_", " ").title()
            else:
                hub_name = INTEGRATION_NAME

            await self.async_set_unique_id(hub_name.lower())
            self._abort_if_unique_id_configured()

            self._data = {
                CONF_HUB_NAME: hub_name,
                CONF_SOURCE_CONFIGS: {},
            }
            if amp:
                zones = _zones_for_integration(self.hass, amp)
                self._data[CONF_AMP_INTEGRATION] = amp
                self._data[CONF_ZONE_ENTITIES] = zones
                self._data[CONF_SOURCES] = _sources_for_zones(self.hass, zones)
                return await self.async_step_setup()
            return await self.async_step_zones()

        return self.async_show_form(
            step_id="user",
            data_schema=_user_schema(self.hass, user_input or {}),
        )

    async def async_step_zones(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            zones = list(user_input.get(CONF_ZONE_ENTITIES) or [])
            if not zones:
                errors["base"] = "no_zones"
            else:
                self._data[CONF_ZONE_ENTITIES] = zones
                self._data[CONF_SOURCES] = _sources_for_zones(self.hass, zones)
                return await self.async_step_setup()
        return self.async_show_form(
            step_id="zones",
            data_schema=_zones_schema(user_input or self._data),
            errors=errors,
        )

    async def async_step_setup(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        defaults = {**self._data, **(user_input or {})}
        current_zones = list(defaults.get(CONF_ZONE_ENTITIES, []))
        source_options = _merge_source_options(
            _sources_for_zones(self.hass, current_zones),
            list(self._data.get(CONF_SOURCES, [])),
        )
        if user_input is not None:
            errors, cleaned_sources = _extract_and_validate_setup(
                user_input, CONF_SOURCES in user_input
            )
            if not errors:
                self._data[CONF_ZONE_ENTITIES] = list(user_input[CONF_ZONE_ENTITIES])
                self._data[CONF_SOURCES] = cleaned_sources
                self._data[CONF_IDLE_TIMEOUT_S] = float(
                    user_input.get(CONF_IDLE_TIMEOUT_S, DEFAULT_IDLE_TIMEOUT_S)
                )
                self._data[CONF_STARTUP_VOLUME] = float(
                    user_input.get(CONF_STARTUP_VOLUME, DEFAULT_STARTUP_VOLUME)
                )
                self._data[CONF_MAX_VOLUME] = float(
                    user_input.get(CONF_MAX_VOLUME, DEFAULT_MAX_VOLUME)
                )
                self._data[CONF_VOLUME_MODE] = str(
                    user_input.get(CONF_VOLUME_MODE, DEFAULT_VOLUME_MODE)
                )
                self._data[CONF_CREATE_JOIN_SWITCHES] = bool(
                    user_input.get(
                        CONF_CREATE_JOIN_SWITCHES, DEFAULT_CREATE_JOIN_SWITCHES
                    )
                )
                return await self.async_step_sources_menu()

        return self.async_show_form(
            step_id="setup",
            data_schema=_setup_schema(defaults, source_options),
            errors=errors,
        )

    async def async_step_sources_menu(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        summary = _source_summary(
            list(self._data.get(CONF_SOURCES, [])),
            self._data.get(CONF_SOURCE_CONFIGS) or {},
        )
        return self.async_show_menu(
            step_id="sources_menu",
            menu_options=["finish", "configure_source"],
            description_placeholders={"sources": summary},
        )

    async def async_step_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        return self.async_create_entry(
            title=self._data[CONF_HUB_NAME],
            data=self._data,
        )

    async def async_step_configure_source(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        sources = list(self._data.get(CONF_SOURCES, []))
        if len(sources) == 1 and user_input is None:
            self._editing_source = sources[0]
            return await self.async_step_source_settings()
        if user_input is not None:
            self._editing_source = str(user_input[CONF_SOURCE_NAME])
            return await self.async_step_source_settings()
        return self.async_show_form(
            step_id="configure_source",
            data_schema=_select_source_schema(
                sources, self._data.get(CONF_SOURCE_CONFIGS) or {}
            ),
        )

    async def async_step_source_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        zones = list(self._data.get(CONF_ZONE_ENTITIES, []))
        sources = list(self._data.get(CONF_SOURCES, []))
        source_configs: dict[str, dict[str, Any]] = self._data.setdefault(
            CONF_SOURCE_CONFIGS, {}
        )
        existing_cfg = source_configs.get(self._editing_source) or {}

        if user_input is not None:
            errors = _validate_source_settings(
                self._editing_source, user_input, zones, sources, source_configs
            )
            if not errors:
                self._pending_source_cfg = _clean_source_settings(user_input)
                if self._pending_source_cfg.get(CONF_POWER_SENSOR):
                    return await self.async_step_source_power()
                source_configs[self._editing_source] = self._pending_source_cfg
                return await self.async_step_sources_menu()
            defaults = user_input
        else:
            defaults = existing_cfg

        return self.async_show_form(
            step_id="source_settings",
            data_schema=_source_settings_schema(defaults, zones),
            errors=errors,
            description_placeholders={"source": self._editing_source},
        )

    async def async_step_source_power(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        source_configs: dict[str, dict[str, Any]] = self._data.setdefault(
            CONF_SOURCE_CONFIGS, {}
        )
        existing_cfg = source_configs.get(self._editing_source) or {}

        if user_input is not None:
            errors = _validate_power(user_input)
            if not errors:
                self._pending_source_cfg.update(user_input)
                source_configs[self._editing_source] = self._pending_source_cfg
                return await self.async_step_sources_menu()
            defaults = user_input
        else:
            defaults = existing_cfg

        return self.async_show_form(
            step_id="source_power",
            data_schema=_power_schema(defaults),
            errors=errors,
            description_placeholders={"source": self._editing_source},
        )

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return WholeHomeAudioOptionsFlow()


class WholeHomeAudioOptionsFlow(config_entries.OptionsFlow):
    """UI options flow for editing hub settings or individual sources."""

    def __init__(self) -> None:
        self._editing_source: str = ""
        self._pending_source_cfg: dict[str, Any] = {}

    def _current_cfg(self) -> dict[str, Any]:
        return copy.deepcopy(dict(self.config_entry.options or self.config_entry.data))

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        cfg = self._current_cfg()
        sources = list(cfg.get(CONF_SOURCES, []))
        menu_options = (
            ["amp_settings", "configure_source"] if sources else ["amp_settings"]
        )
        return self.async_show_menu(
            step_id="init",
            menu_options=menu_options,
        )

    async def async_step_amp_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        existing = self._current_cfg()
        defaults = {**existing, **(user_input or {})}
        current_zones = list(defaults.get(CONF_ZONE_ENTITIES, []))
        source_options = _merge_source_options(
            _sources_for_zones(self.hass, current_zones),
            list(existing.get(CONF_SOURCES, [])),
        )

        if user_input is not None:
            errors, cleaned_sources = _extract_and_validate_setup(
                user_input, CONF_SOURCES in user_input
            )
            if not errors:
                new_zones = list(user_input[CONF_ZONE_ENTITIES])
                new_zone_set = set(new_zones)
                existing[CONF_ZONE_ENTITIES] = new_zones
                existing[CONF_SOURCES] = cleaned_sources
                existing[CONF_IDLE_TIMEOUT_S] = float(
                    user_input.get(CONF_IDLE_TIMEOUT_S, DEFAULT_IDLE_TIMEOUT_S)
                )
                existing[CONF_STARTUP_VOLUME] = float(
                    user_input.get(CONF_STARTUP_VOLUME, DEFAULT_STARTUP_VOLUME)
                )
                existing[CONF_MAX_VOLUME] = float(
                    user_input.get(CONF_MAX_VOLUME, DEFAULT_MAX_VOLUME)
                )
                existing[CONF_VOLUME_MODE] = str(
                    user_input.get(CONF_VOLUME_MODE, DEFAULT_VOLUME_MODE)
                )
                existing[CONF_CREATE_JOIN_SWITCHES] = bool(
                    user_input.get(
                        CONF_CREATE_JOIN_SWITCHES, DEFAULT_CREATE_JOIN_SWITCHES
                    )
                )
                old_sc: dict[str, dict[str, Any]] = existing.get(CONF_SOURCE_CONFIGS) or {}
                pruned_sc: dict[str, dict[str, Any]] = {}
                for src in cleaned_sources:
                    if src in old_sc:
                        sc = dict(old_sc[src])
                        if CONF_WAKE_ZONES in sc:
                            sc[CONF_WAKE_ZONES] = [
                                z for z in sc[CONF_WAKE_ZONES] if z in new_zone_set
                            ]
                        if sc.get(CONF_BACKING_PLAYER) in new_zone_set:
                            sc.pop(CONF_BACKING_PLAYER, None)
                        pruned_sc[src] = sc
                existing[CONF_SOURCE_CONFIGS] = pruned_sc
                return self.async_create_entry(title="", data=existing)

        return self.async_show_form(
            step_id="amp_settings",
            data_schema=_setup_schema(defaults, source_options),
            errors=errors,
        )

    async def async_step_configure_source(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        cfg = self._current_cfg()
        sources = list(cfg.get(CONF_SOURCES, []))
        if len(sources) == 1 and user_input is None:
            self._editing_source = sources[0]
            return await self.async_step_source_settings()
        if user_input is not None:
            self._editing_source = str(user_input[CONF_SOURCE_NAME])
            return await self.async_step_source_settings()
        return self.async_show_form(
            step_id="configure_source",
            data_schema=_select_source_schema(
                sources, cfg.get(CONF_SOURCE_CONFIGS) or {}
            ),
        )

    async def async_step_source_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        cfg = self._current_cfg()
        zones = list(cfg.get(CONF_ZONE_ENTITIES, []))
        sources = list(cfg.get(CONF_SOURCES, []))
        source_configs: dict[str, dict[str, Any]] = cfg.setdefault(
            CONF_SOURCE_CONFIGS, {}
        )
        existing_cfg = source_configs.get(self._editing_source) or {}

        if user_input is not None:
            errors = _validate_source_settings(
                self._editing_source, user_input, zones, sources, source_configs
            )
            if not errors:
                self._pending_source_cfg = _clean_source_settings(user_input)
                if self._pending_source_cfg.get(CONF_POWER_SENSOR):
                    return await self.async_step_source_power()
                source_configs[self._editing_source] = self._pending_source_cfg
                return self.async_create_entry(title="", data=cfg)
            defaults = user_input
        else:
            defaults = existing_cfg

        return self.async_show_form(
            step_id="source_settings",
            data_schema=_source_settings_schema(defaults, zones),
            errors=errors,
            description_placeholders={"source": self._editing_source},
        )

    async def async_step_source_power(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        cfg = self._current_cfg()
        source_configs: dict[str, dict[str, Any]] = cfg.setdefault(
            CONF_SOURCE_CONFIGS, {}
        )
        existing_cfg = source_configs.get(self._editing_source) or {}

        if user_input is not None:
            errors = _validate_power(user_input)
            if not errors:
                self._pending_source_cfg.update(user_input)
                source_configs[self._editing_source] = self._pending_source_cfg
                return self.async_create_entry(title="", data=cfg)
            defaults = user_input
        else:
            defaults = existing_cfg

        return self.async_show_form(
            step_id="source_power",
            data_schema=_power_schema(defaults),
            errors=errors,
            description_placeholders={"source": self._editing_source},
        )
