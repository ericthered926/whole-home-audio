"""Amp-first config and options flows for Whole Home Audio."""
from __future__ import annotations

import asyncio
import copy
import logging
import uuid
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, selector

from .airplay import DEFAULT_AIRPLAY_PORT, parse_airplay_host, preferred_address
from .const import (
    CONF_AIRPLAY_HOST,
    CONF_AMP_INTEGRATION,
    CONF_BACKING_PLAYER,
    CONF_CREATE_JOIN_SWITCHES,
    CONF_DISPLAY_NAME,
    CONF_GROUP_ID,
    CONF_GROUP_NAME,
    CONF_HUB_NAME,
    CONF_IDLE_TIMEOUT_S,
    CONF_MAX_VOLUME,
    CONF_POWER_OFF_DEBOUNCE_S,
    CONF_POWER_OFF_WATTS,
    CONF_POWER_ON_DEBOUNCE_S,
    CONF_POWER_ON_WATTS,
    CONF_POWER_SENSOR,
    CONF_PRESET_EXCLUSIVE,
    CONF_PRESET_ID,
    CONF_PRESET_NAME,
    CONF_PRESET_VOLUME,
    CONF_PRESETS,
    CONF_ROOM_GROUPS,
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


_LOGGER = logging.getLogger(__name__)
_AIRPLAY_SERVICE_TYPE = "_airplay._tcp.local."
_AIRPLAY_DISCOVERY_WAIT_S = 0.8


async def _async_discover_airplay_options(
    hass: HomeAssistant,
) -> list[dict[str, str]]:
    """Browse local ``_airplay._tcp.local.`` services to populate a dropdown.

    Never auto-selects a receiver and falls back to an empty list if Zeroconf
    is unavailable so manual IP entry always works.
    """
    try:
        from homeassistant.components import zeroconf as ha_zeroconf
        from zeroconf import IPVersion, ServiceStateChange
        from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo

        aiozc = await ha_zeroconf.async_get_async_instance(hass)
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("AirPlay Zeroconf discovery unavailable: %s", err)
        return []

    discovered_names: set[str] = set()

    def _on_service_change(
        zc: Any,
        service_type: str,
        name: str,
        state_change: Any,
    ) -> None:
        if state_change is not ServiceStateChange.Removed:
            discovered_names.add(name)

    browser = AsyncServiceBrowser(
        aiozc.zeroconf,
        [_AIRPLAY_SERVICE_TYPE],
        handlers=[_on_service_change],
    )
    try:
        await asyncio.sleep(_AIRPLAY_DISCOVERY_WAIT_S)
    finally:
        await browser.async_cancel()

    if not discovered_names:
        return []

    async def _resolve(service_name: str) -> tuple[str, str] | None:
        info = AsyncServiceInfo(_AIRPLAY_SERVICE_TYPE, service_name)
        try:
            found = await info.async_request(aiozc.zeroconf, timeout=1000)
        except Exception:  # noqa: BLE001
            return None
        if not found:
            return None
        addrs = info.parsed_addresses(IPVersion.V4Only) or info.parsed_addresses()
        if not addrs:
            return None
        ip = preferred_address(addrs)
        port = info.port or DEFAULT_AIRPLAY_PORT
        host_val = f"{ip}:{port}" if port != DEFAULT_AIRPLAY_PORT else ip
        friendly = service_name.removesuffix(f".{_AIRPLAY_SERVICE_TYPE}")
        props = info.properties or {}
        raw_model = props.get(b"model")
        model = (
            raw_model.decode("utf-8", errors="ignore").strip()
            if isinstance(raw_model, (bytes, bytearray))
            else ""
        )
        label = (
            f"{friendly} — {host_val} ({model})"
            if model
            else f"{friendly} — {host_val}"
        )
        return host_val, label

    results = await asyncio.gather(*(_resolve(n) for n in sorted(discovered_names)))
    by_host: dict[str, str] = {}
    for item in results:
        if item is None:
            continue
        host_val, label = item
        by_host.setdefault(host_val, label)

    return [
        {"value": host_val, "label": label}
        for host_val, label in sorted(by_host.items(), key=lambda kv: kv[1].lower())
    ]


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


def _zone_friendly_name(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    if state is not None:
        friendly = state.attributes.get("friendly_name")
        if friendly:
            return str(friendly)
    ent = er.async_get(hass).async_get(entity_id)
    if ent is not None and (ent.name or ent.original_name):
        return str(ent.name or ent.original_name)
    return entity_id.split(".", 1)[-1].replace("_", " ").title()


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


def _source_display_name(source_name: str, sc: dict[str, Any]) -> str:
    display = str(sc.get(CONF_DISPLAY_NAME) or "").strip()
    return display or source_name


def _source_label(source_name: str, sc: dict[str, Any]) -> str:
    display = str(sc.get(CONF_DISPLAY_NAME) or "").strip()
    base = f"{source_name} → {display}" if display and display != source_name else source_name
    tags = _source_tags(sc)
    return f"{base} ({', '.join(tags)})" if tags else base


def _source_summary(sources: list[str], source_configs: dict[str, dict[str, Any]]) -> str:
    return ", ".join(_source_label(src, source_configs.get(src) or {}) for src in sources)


def _group_label(group: dict[str, Any]) -> str:
    name = str(group.get(CONF_GROUP_NAME) or "")
    zones = group.get(CONF_ZONE_ENTITIES) or []
    return f"{name} ({len(zones)} room{'s' if len(zones) != 1 else ''})"


def _groups_summary(groups: list[dict[str, Any]]) -> str:
    if not groups:
        return "None"
    return ", ".join(_group_label(g) for g in groups)


def _group_by_id(room_groups: list[dict[str, Any]], group_id: str) -> dict[str, Any] | None:
    for grp in room_groups:
        if grp.get(CONF_GROUP_ID) == group_id:
            return grp
    return None


def _preset_label(
    preset: dict[str, Any],
    source_configs: dict[str, dict[str, Any]],
    room_groups: list[dict[str, Any]],
) -> str:
    name = str(preset.get(CONF_PRESET_NAME) or "")
    src = str(preset.get(CONF_SOURCE_NAME) or "")
    src_display = _source_display_name(src, source_configs.get(src) or {})
    gid = str(preset.get(CONF_GROUP_ID) or "")
    grp = _group_by_id(room_groups, gid) if gid else None
    grp_zones = list(grp.get(CONF_ZONE_ENTITIES) or []) if grp else []
    explicit_zones = list(preset.get(CONF_ZONE_ENTITIES) or [])
    total_zones = list(dict.fromkeys([*grp_zones, *explicit_zones]))
    parts = [src_display]
    if grp is not None:
        parts.append(str(grp[CONF_GROUP_NAME]))
        if explicit_zones:
            parts.append(f"+{len(explicit_zones)} room{'s' if len(explicit_zones) != 1 else ''}")
    else:
        parts.append(f"{len(total_zones)} room{'s' if len(total_zones) != 1 else ''}")
    if preset.get(CONF_PRESET_VOLUME) is not None:
        parts.append(f"vol {preset[CONF_PRESET_VOLUME]}")
    if preset.get(CONF_PRESET_EXCLUSIVE):
        parts.append("exclusive")
    return f"{name} ({', '.join(parts)})"


def _presets_summary(
    presets: list[dict[str, Any]],
    source_configs: dict[str, dict[str, Any]],
    room_groups: list[dict[str, Any]],
) -> str:
    if not presets:
        return "None"
    return ", ".join(_preset_label(p, source_configs, room_groups) for p in presets)


def _auto_preset_name(
    hass: HomeAssistant,
    source_name: str,
    source_configs: dict[str, dict[str, Any]],
    group_id: str,
    room_groups: list[dict[str, Any]],
    explicit_zones: list[str],
) -> str:
    src_display = _source_display_name(source_name, source_configs.get(source_name) or {})
    grp = _group_by_id(room_groups, group_id) if group_id else None
    if grp is not None:
        grp_name = str(grp[CONF_GROUP_NAME])
        if explicit_zones:
            return f"{grp_name} + {len(explicit_zones)} {src_display}"
        return f"{grp_name} {src_display}"
    if len(explicit_zones) == 1:
        return f"{_zone_friendly_name(hass, explicit_zones[0])} {src_display}"
    return f"{len(explicit_zones)} Rooms {src_display}"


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
    airplay_options: list[dict[str, str]] | None = None,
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
    current_airplay = str(current_cfg.get(CONF_AIRPLAY_HOST) or "").strip() or None
    if airplay_options:
        options = list(airplay_options)
        if current_airplay and not any(o["value"] == current_airplay for o in options):
            options.insert(0, {"value": current_airplay, "label": current_airplay})
        airplay_key: Any = (
            vol.Optional(
                CONF_AIRPLAY_HOST, description={"suggested_value": current_airplay}
            )
            if current_airplay
            else vol.Optional(CONF_AIRPLAY_HOST)
        )
        airplay_sel: Any = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=options,
                custom_value=True,
                mode="dropdown",
            )
        )
    else:
        airplay_key, airplay_sel = _optional_text(CONF_AIRPLAY_HOST, current_airplay)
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


def _select_group_schema(room_groups: list[dict[str, Any]]) -> vol.Schema:
    options = [
        {"value": str(g[CONF_GROUP_ID]), "label": _group_label(g)}
        for g in room_groups
    ]
    return vol.Schema(
        {
            vol.Required(
                CONF_GROUP_ID, default=str(room_groups[0][CONF_GROUP_ID])
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(options=options, mode="dropdown")
            ),
        }
    )


def _group_form_schema(
    defaults: dict[str, Any],
    zone_entities: list[str],
) -> vol.Schema:
    raw_zones = defaults.get(CONF_ZONE_ENTITIES)
    default_zones = (
        list(zone_entities)
        if raw_zones is None
        else [z for z in raw_zones if z in zone_entities]
    )
    zones_cfg_kwargs: dict[str, Any] = {"domain": "media_player", "multiple": True}
    if zone_entities:
        zones_cfg_kwargs["include_entities"] = zone_entities
    return vol.Schema(
        {
            vol.Required(
                CONF_GROUP_NAME, default=str(defaults.get(CONF_GROUP_NAME) or "")
            ): selector.TextSelector(),
            vol.Required(
                CONF_ZONE_ENTITIES, default=default_zones
            ): selector.EntitySelector(selector.EntitySelectorConfig(**zones_cfg_kwargs)),
        }
    )


def _select_preset_schema(
    presets: list[dict[str, Any]],
    source_configs: dict[str, dict[str, Any]],
    room_groups: list[dict[str, Any]],
) -> vol.Schema:
    options = [
        {
            "value": str(p[CONF_PRESET_ID]),
            "label": _preset_label(p, source_configs, room_groups),
        }
        for p in presets
    ]
    return vol.Schema(
        {
            vol.Required(
                CONF_PRESET_ID, default=str(presets[0][CONF_PRESET_ID])
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(options=options, mode="dropdown")
            ),
        }
    )


def _preset_form_schema(
    defaults: dict[str, Any],
    sources: list[str],
    source_configs: dict[str, dict[str, Any]],
    room_groups: list[dict[str, Any]],
    zone_entities: list[str],
) -> vol.Schema:
    name_key, name_sel = _optional_text(CONF_PRESET_NAME, defaults.get(CONF_PRESET_NAME))
    source_options = [
        {
            "value": src,
            "label": _source_display_name(src, source_configs.get(src) or {}),
        }
        for src in sources
    ]
    default_source = defaults.get(CONF_SOURCE_NAME)
    if default_source not in sources:
        default_source = sources[0]

    default_zones = [
        z for z in (defaults.get(CONF_ZONE_ENTITIES) or []) if z in zone_entities
    ]
    zones_cfg_kwargs: dict[str, Any] = {"domain": "media_player", "multiple": True}
    if zone_entities:
        zones_cfg_kwargs["include_entities"] = zone_entities

    vol_override = defaults.get(CONF_PRESET_VOLUME)
    vol_key: Any = (
        vol.Optional(CONF_PRESET_VOLUME, description={"suggested_value": vol_override})
        if vol_override is not None and vol_override != ""
        else vol.Optional(CONF_PRESET_VOLUME)
    )

    fields: dict[Any, Any] = {
        name_key: name_sel,
        vol.Required(CONF_SOURCE_NAME, default=default_source): selector.SelectSelector(
            selector.SelectSelectorConfig(options=source_options, mode="dropdown")
        ),
    }

    if room_groups:
        valid_group_ids = {str(g[CONF_GROUP_ID]) for g in room_groups}
        cur_gid = str(defaults.get(CONF_GROUP_ID) or "")
        if cur_gid not in valid_group_ids:
            cur_gid = ""
        group_options = [
            {"value": str(g[CONF_GROUP_ID]), "label": _group_label(g)}
            for g in room_groups
        ]
        group_key: Any = (
            vol.Optional(CONF_GROUP_ID, description={"suggested_value": cur_gid})
            if cur_gid
            else vol.Optional(CONF_GROUP_ID)
        )
        fields[group_key] = selector.SelectSelector(
            selector.SelectSelectorConfig(options=group_options, mode="dropdown")
        )
        fields[vol.Optional(CONF_ZONE_ENTITIES, default=default_zones)] = (
            selector.EntitySelector(selector.EntitySelectorConfig(**zones_cfg_kwargs))
        )
    else:
        fields[vol.Required(CONF_ZONE_ENTITIES, default=default_zones)] = (
            selector.EntitySelector(selector.EntitySelectorConfig(**zones_cfg_kwargs))
        )

    fields[vol_key] = selector.NumberSelector(
        selector.NumberSelectorConfig(min=0, max=1, step=0.05, mode="box")
    )
    fields[
        vol.Optional(
            CONF_PRESET_EXCLUSIVE,
            default=bool(defaults.get(CONF_PRESET_EXCLUSIVE, False)),
        )
    ] = selector.BooleanSelector()

    return vol.Schema(fields)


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


def _validate_group(
    user_input: dict[str, Any],
    zone_entities: list[str],
    existing_groups: list[dict[str, Any]],
    *,
    editing_group_id: str | None = None,
) -> dict[str, str]:
    name = str(user_input.get(CONF_GROUP_NAME) or "").strip()
    if not name:
        return {"base": "empty_group_name"}
    for other in existing_groups:
        if editing_group_id and other.get(CONF_GROUP_ID) == editing_group_id:
            continue
        if str(other.get(CONF_GROUP_NAME) or "").strip().lower() == name.lower():
            return {"base": "duplicate_group_name"}
    zones = list(user_input.get(CONF_ZONE_ENTITIES) or [])
    if not zones:
        return {"base": "no_zones"}
    if not set(zones).issubset(set(zone_entities)):
        return {"base": "invalid_wake_zones"}
    return {}


def _clean_group(user_input: dict[str, Any], group_id: str) -> dict[str, Any]:
    return {
        CONF_GROUP_ID: group_id,
        CONF_GROUP_NAME: str(user_input[CONF_GROUP_NAME]).strip(),
        CONF_ZONE_ENTITIES: list(dict.fromkeys(user_input[CONF_ZONE_ENTITIES])),
    }


def _validate_preset(
    hass: HomeAssistant,
    user_input: dict[str, Any],
    zone_entities: list[str],
    room_groups: list[dict[str, Any]],
    source_configs: dict[str, dict[str, Any]],
    existing_presets: list[dict[str, Any]],
    *,
    editing_preset_id: str | None = None,
) -> tuple[dict[str, str], str]:
    group_id = str(user_input.get(CONF_GROUP_ID) or "").strip()
    grp = _group_by_id(room_groups, group_id) if group_id else None
    explicit_zones = list(user_input.get(CONF_ZONE_ENTITIES) or [])
    if not set(explicit_zones).issubset(set(zone_entities)):
        return {"base": "invalid_wake_zones"}, ""
    resolved_zones = list(
        dict.fromkeys(
            [*(grp.get(CONF_ZONE_ENTITIES) or [] if grp else []), *explicit_zones]
        )
    )
    if not resolved_zones:
        return {"base": "no_zones"}, ""

    custom_name = str(user_input.get(CONF_PRESET_NAME) or "").strip()
    name = custom_name or _auto_preset_name(
        hass,
        str(user_input[CONF_SOURCE_NAME]).strip(),
        source_configs,
        group_id if grp is not None else "",
        room_groups,
        explicit_zones,
    )
    for other in existing_presets:
        if editing_preset_id and other.get(CONF_PRESET_ID) == editing_preset_id:
            continue
        if str(other.get(CONF_PRESET_NAME) or "").strip().lower() == name.lower():
            return {"base": "duplicate_preset_name"}, ""
    return {}, name


def _clean_preset(
    user_input: dict[str, Any],
    preset_id: str,
    resolved_name: str,
    valid_group_ids: set[str],
) -> dict[str, Any]:
    out: dict[str, Any] = {
        CONF_PRESET_ID: preset_id,
        CONF_PRESET_NAME: resolved_name,
        CONF_SOURCE_NAME: str(user_input[CONF_SOURCE_NAME]).strip(),
        CONF_ZONE_ENTITIES: list(dict.fromkeys(user_input.get(CONF_ZONE_ENTITIES) or [])),
        CONF_PRESET_EXCLUSIVE: bool(user_input.get(CONF_PRESET_EXCLUSIVE, False)),
    }
    group_id = str(user_input.get(CONF_GROUP_ID) or "").strip()
    if group_id and group_id in valid_group_ids:
        out[CONF_GROUP_ID] = group_id
    raw_vol = user_input.get(CONF_PRESET_VOLUME)
    if raw_vol is not None and raw_vol != "":
        out[CONF_PRESET_VOLUME] = round(max(0.0, min(1.0, float(raw_vol))), 3)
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
        self._airplay_options: list[dict[str, str]] | None = None

    async def _get_airplay_options(self) -> list[dict[str, str]]:
        if self._airplay_options is None:
            self._airplay_options = await _async_discover_airplay_options(self.hass)
        return self._airplay_options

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
                CONF_ROOM_GROUPS: [],
                CONF_PRESETS: [],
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
        source_configs = self._data.get(CONF_SOURCE_CONFIGS) or {}
        room_groups = list(self._data.get(CONF_ROOM_GROUPS, []))
        summary = _source_summary(
            list(self._data.get(CONF_SOURCES, [])),
            source_configs,
        )
        groups_summary = _groups_summary(room_groups)
        presets_summary = _presets_summary(
            list(self._data.get(CONF_PRESETS, [])),
            source_configs,
            room_groups,
        )
        return self.async_show_menu(
            step_id="sources_menu",
            menu_options=["finish", "configure_source", "add_group", "add_preset"],
            description_placeholders={
                "sources": summary,
                "groups": groups_summary,
                "presets": presets_summary,
            },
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

        airplay_options = await self._get_airplay_options()
        return self.async_show_form(
            step_id="source_settings",
            data_schema=_source_settings_schema(defaults, zones, airplay_options),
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

    async def async_step_add_group(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        zones = list(self._data.get(CONF_ZONE_ENTITIES, []))
        groups: list[dict[str, Any]] = self._data.setdefault(CONF_ROOM_GROUPS, [])

        if user_input is not None:
            errors = _validate_group(user_input, zones, groups)
            if not errors:
                groups.append(_clean_group(user_input, uuid.uuid4().hex[:8]))
                return await self.async_step_sources_menu()

        return self.async_show_form(
            step_id="add_group",
            data_schema=_group_form_schema(user_input or {}, zones),
            errors=errors,
        )

    async def async_step_add_preset(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        zones = list(self._data.get(CONF_ZONE_ENTITIES, []))
        sources = list(self._data.get(CONF_SOURCES, []))
        source_configs = self._data.get(CONF_SOURCE_CONFIGS) or {}
        room_groups = list(self._data.get(CONF_ROOM_GROUPS, []))
        presets: list[dict[str, Any]] = self._data.setdefault(CONF_PRESETS, [])

        if user_input is not None:
            errors, resolved_name = _validate_preset(
                self.hass, user_input, zones, room_groups, source_configs, presets
            )
            if not errors:
                valid_group_ids = {str(g[CONF_GROUP_ID]) for g in room_groups}
                presets.append(
                    _clean_preset(
                        user_input,
                        uuid.uuid4().hex[:8],
                        resolved_name,
                        valid_group_ids,
                    )
                )
                return await self.async_step_sources_menu()

        return self.async_show_form(
            step_id="add_preset",
            data_schema=_preset_form_schema(
                user_input or {}, sources, source_configs, room_groups, zones
            ),
            errors=errors,
        )

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return WholeHomeAudioOptionsFlow()


class WholeHomeAudioOptionsFlow(config_entries.OptionsFlow):
    """UI options flow for editing hub settings, sources, groups, and switches."""

    def __init__(self) -> None:
        self._editing_source: str = ""
        self._pending_source_cfg: dict[str, Any] = {}
        self._editing_group_id: str = ""
        self._editing_preset_id: str = ""
        self._airplay_options: list[dict[str, str]] | None = None

    async def _get_airplay_options(self) -> list[dict[str, str]]:
        if self._airplay_options is None:
            self._airplay_options = await _async_discover_airplay_options(self.hass)
        return self._airplay_options

    def _current_cfg(self) -> dict[str, Any]:
        return copy.deepcopy(dict(self.config_entry.options or self.config_entry.data))

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        cfg = self._current_cfg()
        sources = list(cfg.get(CONF_SOURCES, []))
        menu_options = (
            ["amp_settings", "configure_source", "groups_menu", "presets_menu"]
            if sources
            else ["amp_settings"]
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
                new_source_set = set(cleaned_sources)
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

                pruned_groups: list[dict[str, Any]] = []
                valid_group_ids: set[str] = set()
                for grp in existing.get(CONF_ROOM_GROUPS) or []:
                    if not isinstance(grp, dict):
                        continue
                    kept_zones = [
                        z for z in grp.get(CONF_ZONE_ENTITIES, []) if z in new_zone_set
                    ]
                    if not kept_zones:
                        continue
                    updated_grp = dict(grp)
                    updated_grp[CONF_ZONE_ENTITIES] = kept_zones
                    pruned_groups.append(updated_grp)
                    valid_group_ids.add(str(updated_grp[CONF_GROUP_ID]))
                existing[CONF_ROOM_GROUPS] = pruned_groups

                pruned_presets: list[dict[str, Any]] = []
                for preset in existing.get(CONF_PRESETS) or []:
                    if not isinstance(preset, dict):
                        continue
                    if preset.get(CONF_SOURCE_NAME) not in new_source_set:
                        continue
                    updated_preset = dict(preset)
                    gid = str(updated_preset.get(CONF_GROUP_ID) or "")
                    if gid and gid not in valid_group_ids:
                        updated_preset.pop(CONF_GROUP_ID, None)
                        gid = ""
                    kept_zones = [
                        z for z in updated_preset.get(CONF_ZONE_ENTITIES, []) if z in new_zone_set
                    ]
                    updated_preset[CONF_ZONE_ENTITIES] = kept_zones
                    if not gid and not kept_zones:
                        continue
                    pruned_presets.append(updated_preset)
                existing[CONF_PRESETS] = pruned_presets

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

        airplay_options = await self._get_airplay_options()
        return self.async_show_form(
            step_id="source_settings",
            data_schema=_source_settings_schema(defaults, zones, airplay_options),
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

    # -- reusable room groups -----------------------------------------------

    async def async_step_groups_menu(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        cfg = self._current_cfg()
        groups = list(cfg.get(CONF_ROOM_GROUPS) or [])
        if not groups:
            return await self.async_step_add_group()
        return self.async_show_menu(
            step_id="groups_menu",
            menu_options=["add_group", "edit_group", "remove_group"],
            description_placeholders={"groups": _groups_summary(groups)},
        )

    async def async_step_add_group(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        cfg = self._current_cfg()
        zones = list(cfg.get(CONF_ZONE_ENTITIES, []))
        groups: list[dict[str, Any]] = cfg.setdefault(CONF_ROOM_GROUPS, [])

        if user_input is not None:
            errors = _validate_group(user_input, zones, groups)
            if not errors:
                groups.append(_clean_group(user_input, uuid.uuid4().hex[:8]))
                return self.async_create_entry(title="", data=cfg)

        return self.async_show_form(
            step_id="add_group",
            data_schema=_group_form_schema(user_input or {}, zones),
            errors=errors,
        )

    async def async_step_edit_group(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        cfg = self._current_cfg()
        groups = list(cfg.get(CONF_ROOM_GROUPS) or [])
        if not groups:
            return await self.async_step_add_group()
        if len(groups) == 1 and user_input is None:
            self._editing_group_id = str(groups[0][CONF_GROUP_ID])
            return await self.async_step_edit_group_form()
        if user_input is not None:
            self._editing_group_id = str(user_input[CONF_GROUP_ID])
            return await self.async_step_edit_group_form()
        return self.async_show_form(
            step_id="edit_group",
            data_schema=_select_group_schema(groups),
        )

    async def async_step_edit_group_form(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        cfg = self._current_cfg()
        zones = list(cfg.get(CONF_ZONE_ENTITIES, []))
        groups: list[dict[str, Any]] = cfg.setdefault(CONF_ROOM_GROUPS, [])
        idx = next(
            (i for i, g in enumerate(groups) if g.get(CONF_GROUP_ID) == self._editing_group_id),
            None,
        )
        if idx is None:
            return await self.async_step_groups_menu()

        if user_input is not None:
            errors = _validate_group(
                user_input, zones, groups, editing_group_id=self._editing_group_id
            )
            if not errors:
                groups[idx] = _clean_group(user_input, self._editing_group_id)
                return self.async_create_entry(title="", data=cfg)
            defaults = user_input
        else:
            defaults = groups[idx]

        return self.async_show_form(
            step_id="edit_group_form",
            data_schema=_group_form_schema(defaults, zones),
            errors=errors,
        )

    async def async_step_remove_group(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        cfg = self._current_cfg()
        groups: list[dict[str, Any]] = list(cfg.get(CONF_ROOM_GROUPS) or [])
        if not groups:
            return await self.async_step_groups_menu()
        if user_input is not None:
            target_id = str(user_input[CONF_GROUP_ID])
            removed = _group_by_id(groups, target_id)
            removed_zones = list(removed.get(CONF_ZONE_ENTITIES) or []) if removed else []
            cfg[CONF_ROOM_GROUPS] = [
                g for g in groups if g.get(CONF_GROUP_ID) != target_id
            ]
            # Preserve any switch that referenced the deleted group by snapshotting its rooms.
            updated_presets: list[dict[str, Any]] = []
            for preset in cfg.get(CONF_PRESETS) or []:
                p = dict(preset)
                if p.get(CONF_GROUP_ID) == target_id:
                    p.pop(CONF_GROUP_ID, None)
                    p[CONF_ZONE_ENTITIES] = list(
                        dict.fromkeys([*removed_zones, *(p.get(CONF_ZONE_ENTITIES) or [])])
                    )
                updated_presets.append(p)
            cfg[CONF_PRESETS] = updated_presets
            return self.async_create_entry(title="", data=cfg)
        return self.async_show_form(
            step_id="remove_group",
            data_schema=_select_group_schema(groups),
        )

    # -- opt-in room/group + source switches --------------------------------

    async def async_step_presets_menu(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        cfg = self._current_cfg()
        presets = list(cfg.get(CONF_PRESETS) or [])
        if not presets:
            return await self.async_step_add_preset()
        summary = _presets_summary(
            presets,
            cfg.get(CONF_SOURCE_CONFIGS) or {},
            list(cfg.get(CONF_ROOM_GROUPS) or []),
        )
        return self.async_show_menu(
            step_id="presets_menu",
            menu_options=["add_preset", "edit_preset", "remove_preset"],
            description_placeholders={"presets": summary},
        )

    async def async_step_add_preset(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        cfg = self._current_cfg()
        zones = list(cfg.get(CONF_ZONE_ENTITIES, []))
        sources = list(cfg.get(CONF_SOURCES, []))
        source_configs = cfg.get(CONF_SOURCE_CONFIGS) or {}
        room_groups = list(cfg.get(CONF_ROOM_GROUPS) or [])
        presets: list[dict[str, Any]] = cfg.setdefault(CONF_PRESETS, [])

        if user_input is not None:
            errors, resolved_name = _validate_preset(
                self.hass, user_input, zones, room_groups, source_configs, presets
            )
            if not errors:
                valid_group_ids = {str(g[CONF_GROUP_ID]) for g in room_groups}
                presets.append(
                    _clean_preset(
                        user_input,
                        uuid.uuid4().hex[:8],
                        resolved_name,
                        valid_group_ids,
                    )
                )
                return self.async_create_entry(title="", data=cfg)

        return self.async_show_form(
            step_id="add_preset",
            data_schema=_preset_form_schema(
                user_input or {}, sources, source_configs, room_groups, zones
            ),
            errors=errors,
        )

    async def async_step_edit_preset(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        cfg = self._current_cfg()
        presets = list(cfg.get(CONF_PRESETS) or [])
        if not presets:
            return await self.async_step_add_preset()
        if len(presets) == 1 and user_input is None:
            self._editing_preset_id = str(presets[0][CONF_PRESET_ID])
            return await self.async_step_edit_preset_form()
        if user_input is not None:
            self._editing_preset_id = str(user_input[CONF_PRESET_ID])
            return await self.async_step_edit_preset_form()
        return self.async_show_form(
            step_id="edit_preset",
            data_schema=_select_preset_schema(
                presets,
                cfg.get(CONF_SOURCE_CONFIGS) or {},
                list(cfg.get(CONF_ROOM_GROUPS) or []),
            ),
        )

    async def async_step_edit_preset_form(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        cfg = self._current_cfg()
        zones = list(cfg.get(CONF_ZONE_ENTITIES, []))
        sources = list(cfg.get(CONF_SOURCES, []))
        source_configs = cfg.get(CONF_SOURCE_CONFIGS) or {}
        room_groups = list(cfg.get(CONF_ROOM_GROUPS) or [])
        presets: list[dict[str, Any]] = cfg.setdefault(CONF_PRESETS, [])
        idx = next(
            (i for i, p in enumerate(presets) if p.get(CONF_PRESET_ID) == self._editing_preset_id),
            None,
        )
        if idx is None:
            return await self.async_step_presets_menu()

        if user_input is not None:
            errors, resolved_name = _validate_preset(
                self.hass,
                user_input,
                zones,
                room_groups,
                source_configs,
                presets,
                editing_preset_id=self._editing_preset_id,
            )
            if not errors:
                valid_group_ids = {str(g[CONF_GROUP_ID]) for g in room_groups}
                presets[idx] = _clean_preset(
                    user_input,
                    self._editing_preset_id,
                    resolved_name,
                    valid_group_ids,
                )
                return self.async_create_entry(title="", data=cfg)
            defaults = user_input
        else:
            defaults = presets[idx]

        return self.async_show_form(
            step_id="edit_preset_form",
            data_schema=_preset_form_schema(
                defaults, sources, source_configs, room_groups, zones
            ),
            errors=errors,
        )

    async def async_step_remove_preset(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        cfg = self._current_cfg()
        presets: list[dict[str, Any]] = list(cfg.get(CONF_PRESETS) or [])
        if not presets:
            return await self.async_step_presets_menu()
        if user_input is not None:
            target_id = str(user_input[CONF_PRESET_ID])
            cfg[CONF_PRESETS] = [p for p in presets if p.get(CONF_PRESET_ID) != target_id]
            return self.async_create_entry(title="", data=cfg)
        return self.async_show_form(
            step_id="remove_preset",
            data_schema=_select_preset_schema(
                presets,
                cfg.get(CONF_SOURCE_CONFIGS) or {},
                list(cfg.get(CONF_ROOM_GROUPS) or []),
            ),
        )
