"""Config and options flows for Whole Home Audio.

Setup only asks for the amp, its rooms and its sources. Everything else is
optional and lives in the options.
"""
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
    CONF_GROUP_ID,
    CONF_GROUP_NAME,
    CONF_HUB_NAME,
    CONF_IDLE_TIMEOUT_S,
    CONF_MAX_VOLUME,
    CONF_PRESET_EXCLUSIVE,
    CONF_PRESET_ID,
    CONF_PRESET_NAME,
    CONF_PRESET_VOLUME,
    CONF_PRESETS,
    CONF_REMOVE,
    CONF_ROOM_GROUPS,
    CONF_SOURCE_CONFIGS,
    CONF_SOURCE_NAME,
    CONF_SOURCES,
    CONF_STARTUP_VOLUME,
    CONF_WAKE_ZONES,
    CONF_ZONE_ENTITIES,
    DEFAULT_IDLE_TIMEOUT_S,
    DEFAULT_MAX_VOLUME,
    DEFAULT_STARTUP_VOLUME,
    DOMAIN,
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
        zeroconf: Any,
        service_type: str,
        name: str,
        state_change: Any,
    ) -> None:
        if state_change is not ServiceStateChange.Removed:
            discovered_names.add(name)

    browser: Any = None
    try:
        browser = AsyncServiceBrowser(
            aiozc.zeroconf,
            [_AIRPLAY_SERVICE_TYPE],
            handlers=[_on_service_change],
        )
        await asyncio.sleep(_AIRPLAY_DISCOVERY_WAIT_S)
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("AirPlay Zeroconf discovery failed: %s", err)
        return []
    finally:
        if browser is not None:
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
        if port != DEFAULT_AIRPLAY_PORT:
            host_val = f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}"
        else:
            host_val = ip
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


def _amp_zones(hass: HomeAssistant) -> dict[str, list[str]]:
    """Return the enabled media players of every other integration."""
    zones: dict[str, list[str]] = {}
    for ent in er.async_get(hass).entities.values():
        if ent.domain == "media_player" and ent.platform != DOMAIN and not ent.disabled_by:
            zones.setdefault(ent.platform, []).append(ent.entity_id)
    return {platform: sorted(zones[platform]) for platform in sorted(zones)}


def _sources_of(hass: HomeAssistant, zones: list[str], existing: list[str]) -> list[str]:
    """Return the sources the amp offers, and those in use if it is offline."""
    sources: dict[str, None] = {}
    for entity_id in zones:
        if (state := hass.states.get(entity_id)) is not None:
            sources.update(dict.fromkeys(state.attributes.get("source_list") or ()))
    return list(dict.fromkeys([*sources, *existing]))


def _room_name(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    return state.name if state is not None else entity_id


def _find(items: list[dict[str, Any]], key: str, value: Any) -> dict[str, Any] | None:
    return next((item for item in items if value and item.get(key) == value), None)


# -- form fields ------------------------------------------------------------


def _optional(key: str, current: Any) -> vol.Optional:
    """Return an optional field that can be cleared, unlike one with a default."""
    if current in (None, ""):
        return vol.Optional(key)
    return vol.Optional(key, description={"suggested_value": current})


def _rooms(zones: list[str]) -> selector.EntitySelector:
    return selector.EntitySelector(
        selector.EntitySelectorConfig(include_entities=zones, multiple=True)
    )


def _number(low: float, high: float, step: float, mode: str) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(min=low, max=high, step=step, mode=mode)
    )


def _choice(options: list[Any], **config: Any) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(options=options, **{"mode": "dropdown", **config})
    )


def _pick(key: str, items: list[dict[str, Any]], id_key: str, name_key: str) -> vol.Schema:
    options = [{"value": item[id_key], "label": item[name_key]} for item in items]
    return vol.Schema({vol.Required(key, default=options[0]["value"]): _choice(options)})


# -- forms ------------------------------------------------------------------


def _amp_schema(cfg: dict[str, Any], source_options: list[str]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_ZONE_ENTITIES, default=cfg[CONF_ZONE_ENTITIES]
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="media_player", multiple=True)
            ),
            vol.Required(CONF_SOURCES, default=cfg[CONF_SOURCES]): _choice(
                source_options, multiple=True, mode="list"
            ),
            vol.Required(
                CONF_IDLE_TIMEOUT_S,
                default=cfg.get(CONF_IDLE_TIMEOUT_S, DEFAULT_IDLE_TIMEOUT_S),
            ): _number(0, 7200, 15, "box"),
            vol.Required(
                CONF_STARTUP_VOLUME,
                default=cfg.get(CONF_STARTUP_VOLUME, DEFAULT_STARTUP_VOLUME),
            ): _number(0, 1, 0.05, "slider"),
            vol.Required(
                CONF_MAX_VOLUME, default=cfg.get(CONF_MAX_VOLUME, DEFAULT_MAX_VOLUME)
            ): _number(0.05, 1, 0.05, "slider"),
        }
    )


def _amp_errors(user_input: dict[str, Any]) -> dict[str, str]:
    if not user_input[CONF_ZONE_ENTITIES]:
        return {"base": "no_zones"}
    if not user_input[CONF_SOURCES]:
        return {"base": "no_sources"}
    return {}


def _source_schema(
    current: dict[str, Any], zones: list[str], receivers: list[dict[str, str]]
) -> vol.Schema:
    host = current.get(CONF_AIRPLAY_HOST)
    if receivers:
        if host and not _find(receivers, "value", host):
            receivers = [{"value": host, "label": host}, *receivers]
        airplay_field: Any = _choice(receivers, custom_value=True)
    else:
        airplay_field = selector.TextSelector()
    return vol.Schema(
        {
            _optional(CONF_AIRPLAY_HOST, host): airplay_field,
            vol.Optional(
                CONF_WAKE_ZONES,
                default=[z for z in current.get(CONF_WAKE_ZONES) or [] if z in zones],
            ): _rooms(zones),
            _optional(
                CONF_IDLE_TIMEOUT_S, current.get(CONF_IDLE_TIMEOUT_S)
            ): _number(0, 7200, 15, "box"),
            _optional(
                CONF_BACKING_PLAYER, current.get(CONF_BACKING_PLAYER)
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="media_player", exclude_entities=zones)
            ),
        }
    )


def _source_errors(user_input: dict[str, Any]) -> dict[str, str]:
    if host := user_input.get(CONF_AIRPLAY_HOST):
        try:
            parse_airplay_host(host)
        except ValueError:
            return {CONF_AIRPLAY_HOST: "invalid_airplay_host"}
    return {}


def _group_schema(current: dict[str, Any], zones: list[str], editing: bool) -> vol.Schema:
    fields: dict[Any, Any] = {
        vol.Required(
            CONF_GROUP_NAME, default=current.get(CONF_GROUP_NAME, "")
        ): selector.TextSelector(),
        vol.Required(
            CONF_ZONE_ENTITIES, default=current.get(CONF_ZONE_ENTITIES, zones)
        ): _rooms(zones),
    }
    if editing:
        fields[vol.Optional(CONF_REMOVE, default=False)] = selector.BooleanSelector()
    return vol.Schema(fields)


def _preset_schema(
    current: dict[str, Any], cfg: dict[str, Any], editing: bool
) -> vol.Schema:
    sources = cfg[CONF_SOURCES]
    groups = cfg[CONF_ROOM_GROUPS]
    fields: dict[Any, Any] = {
        _optional(CONF_PRESET_NAME, current.get(CONF_PRESET_NAME)): selector.TextSelector(),
        vol.Required(
            CONF_SOURCE_NAME, default=current.get(CONF_SOURCE_NAME, sources[0])
        ): _choice(sources),
    }
    if groups:
        fields[_optional(CONF_GROUP_ID, current.get(CONF_GROUP_ID))] = _choice(
            [{"value": g[CONF_GROUP_ID], "label": g[CONF_GROUP_NAME]} for g in groups]
        )
    fields[
        vol.Optional(CONF_ZONE_ENTITIES, default=current.get(CONF_ZONE_ENTITIES, []))
    ] = _rooms(cfg[CONF_ZONE_ENTITIES])
    fields[_optional(CONF_PRESET_VOLUME, current.get(CONF_PRESET_VOLUME))] = _number(
        0, 1, 0.05, "box"
    )
    fields[
        vol.Optional(
            CONF_PRESET_EXCLUSIVE, default=current.get(CONF_PRESET_EXCLUSIVE, False)
        )
    ] = selector.BooleanSelector()
    if editing:
        fields[vol.Optional(CONF_REMOVE, default=False)] = selector.BooleanSelector()
    return vol.Schema(fields)


def _name_taken(
    items: list[dict[str, Any]], id_key: str, name_key: str, own_id: str, name: str
) -> bool:
    return any(
        item[id_key] != own_id and item[name_key].lower() == name.lower() for item in items
    )


def _prune(cfg: dict[str, Any]) -> None:
    """Drop rooms and sources that are no longer part of the hub."""
    zones, sources = cfg[CONF_ZONE_ENTITIES], cfg[CONF_SOURCES]
    cfg[CONF_SOURCE_CONFIGS] = {
        source: source_cfg
        for source, source_cfg in cfg[CONF_SOURCE_CONFIGS].items()
        if source in sources
    }
    for source_cfg in cfg[CONF_SOURCE_CONFIGS].values():
        source_cfg[CONF_WAKE_ZONES] = [
            z for z in source_cfg.get(CONF_WAKE_ZONES, []) if z in zones
        ]
        if source_cfg.get(CONF_BACKING_PLAYER) in zones:
            del source_cfg[CONF_BACKING_PLAYER]
    for item in (*cfg[CONF_ROOM_GROUPS], *cfg[CONF_PRESETS]):
        item[CONF_ZONE_ENTITIES] = [
            z for z in item.get(CONF_ZONE_ENTITIES, []) if z in zones
        ]
    cfg[CONF_ROOM_GROUPS] = [g for g in cfg[CONF_ROOM_GROUPS] if g[CONF_ZONE_ENTITIES]]
    cfg[CONF_PRESETS] = [
        p
        for p in cfg[CONF_PRESETS]
        if p[CONF_SOURCE_NAME] in sources
        and (
            p[CONF_ZONE_ENTITIES]
            or _find(cfg[CONF_ROOM_GROUPS], CONF_GROUP_ID, p.get(CONF_GROUP_ID))
        )
    ]


class WholeHomeAudioConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Add an amplifier."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        amps = _amp_zones(self.hass)
        if not amps:
            return self.async_abort(reason="no_amp")
        if user_input is not None:
            amp = user_input[CONF_AMP_INTEGRATION]
            name = user_input.get(CONF_HUB_NAME) or amp.replace("_", " ").title()
            await self.async_set_unique_id(name.lower())
            self._abort_if_unique_id_configured()
            self._data = {
                CONF_HUB_NAME: name,
                CONF_ZONE_ENTITIES: amps[amp],
                CONF_SOURCES: _sources_of(self.hass, amps[amp], []),
            }
            return await self.async_step_setup()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_AMP_INTEGRATION): _choice(list(amps)),
                    vol.Optional(CONF_HUB_NAME): selector.TextSelector(),
                }
            ),
        )

    async def async_step_setup(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        source_options = self._data[CONF_SOURCES]
        if not source_options:
            return self.async_abort(reason="no_sources_found")
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := _amp_errors(user_input)):
            return self.async_create_entry(
                title=self._data[CONF_HUB_NAME], data={**self._data, **user_input}
            )
        return self.async_show_form(
            step_id="setup",
            data_schema=_amp_schema({**self._data, **(user_input or {})}, source_options),
            errors=errors,
        )

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return WholeHomeAudioOptionsFlow()


class WholeHomeAudioOptionsFlow(config_entries.OptionsFlow):
    """Edit the hub, its sources, room groups and preset switches."""

    def __init__(self) -> None:
        self._editing = ""
        self._receivers: list[dict[str, str]] | None = None

    def _config(self) -> dict[str, Any]:
        """Return a copy of the settings to change and save."""
        entry = self.config_entry
        cfg = copy.deepcopy(dict(entry.options or entry.data))
        cfg[CONF_SOURCE_CONFIGS] = cfg.get(CONF_SOURCE_CONFIGS) or {}
        cfg[CONF_ROOM_GROUPS] = cfg.get(CONF_ROOM_GROUPS) or []
        cfg[CONF_PRESETS] = cfg.get(CONF_PRESETS) or []
        return cfg

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        cfg = self._config()
        menu = ["configure_source", "add_preset"]
        if cfg[CONF_PRESETS]:
            menu.append("edit_preset")
        menu.append("add_group")
        if cfg[CONF_ROOM_GROUPS]:
            menu.append("edit_group")
        return self.async_show_menu(step_id="init", menu_options=[*menu, "amp_settings"])

    async def async_step_amp_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        cfg = self._config()
        source_options = _sources_of(self.hass, cfg[CONF_ZONE_ENTITIES], cfg[CONF_SOURCES])
        errors: dict[str, str] = {}
        if user_input is not None:
            cfg.update(user_input)
            if not (errors := _amp_errors(user_input)):
                _prune(cfg)
                return self.async_create_entry(data=cfg)
        return self.async_show_form(
            step_id="amp_settings",
            data_schema=_amp_schema(cfg, source_options),
            errors=errors,
        )

    # -- sources ------------------------------------------------------------

    async def async_step_configure_source(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            self._editing = user_input[CONF_SOURCE_NAME]
            return await self.async_step_source_settings()
        sources = self._config()[CONF_SOURCES]
        return self.async_show_form(
            step_id="configure_source",
            data_schema=vol.Schema(
                {vol.Required(CONF_SOURCE_NAME, default=sources[0]): _choice(sources)}
            ),
        )

    async def async_step_source_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        cfg = self._config()
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := _source_errors(user_input)):
            cfg[CONF_SOURCE_CONFIGS][self._editing] = user_input
            return self.async_create_entry(data=cfg)
        if self._receivers is None:
            self._receivers = await _async_discover_airplay_options(self.hass)
        current = user_input or cfg[CONF_SOURCE_CONFIGS].get(self._editing) or {}
        return self.async_show_form(
            step_id="source_settings",
            data_schema=_source_schema(current, cfg[CONF_ZONE_ENTITIES], self._receivers),
            errors=errors,
            description_placeholders={"source": self._editing},
        )

    # -- room groups --------------------------------------------------------

    async def async_step_add_group(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        self._editing = ""
        return await self._async_group_form("add_group", user_input)

    async def async_step_edit_group(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            self._editing = user_input[CONF_GROUP_ID]
            return await self.async_step_edit_group_form()
        groups = self._config()[CONF_ROOM_GROUPS]
        return self.async_show_form(
            step_id="edit_group",
            data_schema=_pick(CONF_GROUP_ID, groups, CONF_GROUP_ID, CONF_GROUP_NAME),
        )

    async def async_step_edit_group_form(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        return await self._async_group_form("edit_group_form", user_input)

    async def _async_group_form(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> config_entries.ConfigFlowResult:
        cfg = self._config()
        groups = cfg[CONF_ROOM_GROUPS]
        group = _find(groups, CONF_GROUP_ID, self._editing)
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input[CONF_GROUP_NAME].strip()
            if user_input.pop(CONF_REMOVE, False):
                groups.remove(group)
                # Presets keep the rooms they had through the group
                for preset in cfg[CONF_PRESETS]:
                    if preset.get(CONF_GROUP_ID) == self._editing:
                        del preset[CONF_GROUP_ID]
                        preset[CONF_ZONE_ENTITIES] = list(
                            dict.fromkeys(
                                [*group[CONF_ZONE_ENTITIES], *preset[CONF_ZONE_ENTITIES]]
                            )
                        )
                return self.async_create_entry(data=cfg)
            if not name:
                errors[CONF_GROUP_NAME] = "empty_name"
            elif _name_taken(groups, CONF_GROUP_ID, CONF_GROUP_NAME, self._editing, name):
                errors[CONF_GROUP_NAME] = "duplicate_name"
            elif not user_input[CONF_ZONE_ENTITIES]:
                errors["base"] = "no_zones"
            else:
                if group is None:
                    group = {CONF_GROUP_ID: uuid.uuid4().hex[:8]}
                    groups.append(group)
                group.update({**user_input, CONF_GROUP_NAME: name})
                return self.async_create_entry(data=cfg)
        return self.async_show_form(
            step_id=step_id,
            data_schema=_group_schema(
                user_input or group or {}, cfg[CONF_ZONE_ENTITIES], group is not None
            ),
            errors=errors,
        )

    # -- preset switches ----------------------------------------------------

    async def async_step_add_preset(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        self._editing = ""
        return await self._async_preset_form("add_preset", user_input)

    async def async_step_edit_preset(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            self._editing = user_input[CONF_PRESET_ID]
            return await self.async_step_edit_preset_form()
        presets = self._config()[CONF_PRESETS]
        return self.async_show_form(
            step_id="edit_preset",
            data_schema=_pick(CONF_PRESET_ID, presets, CONF_PRESET_ID, CONF_PRESET_NAME),
        )

    async def async_step_edit_preset_form(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        return await self._async_preset_form("edit_preset_form", user_input)

    async def _async_preset_form(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> config_entries.ConfigFlowResult:
        cfg = self._config()
        presets = cfg[CONF_PRESETS]
        preset = _find(presets, CONF_PRESET_ID, self._editing)
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.pop(CONF_REMOVE, False):
                presets.remove(preset)
                return self.async_create_entry(data=cfg)
            group = _find(cfg[CONF_ROOM_GROUPS], CONF_GROUP_ID, user_input.get(CONF_GROUP_ID))
            rooms = user_input[CONF_ZONE_ENTITIES]
            name = (user_input.get(CONF_PRESET_NAME) or "").strip()
            if not name:
                names = [group[CONF_GROUP_NAME]] if group else []
                names += [_room_name(self.hass, room) for room in rooms]
                name = f"{' + '.join(names)} {user_input[CONF_SOURCE_NAME]}"
            if not group and not rooms:
                errors["base"] = "no_zones"
            elif _name_taken(presets, CONF_PRESET_ID, CONF_PRESET_NAME, self._editing, name):
                errors[CONF_PRESET_NAME] = "duplicate_name"
            else:
                new = {
                    **user_input,
                    CONF_PRESET_ID: self._editing or uuid.uuid4().hex[:8],
                    CONF_PRESET_NAME: name,
                }
                if preset is None:
                    presets.append(new)
                else:
                    presets[presets.index(preset)] = new
                return self.async_create_entry(data=cfg)
        return self.async_show_form(
            step_id=step_id,
            data_schema=_preset_schema(user_input or preset or {}, cfg, preset is not None),
            errors=errors,
        )
