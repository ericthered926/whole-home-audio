"""Grouped source media_player entities for Whole Home Audio."""
from __future__ import annotations

from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    INTEGRATION_NAME,
    source_device_identifier,
    stream_unique_id,
)
from .coordinator import AudioHub, StreamCoordinator

_BASE_FEATURES = (
    MediaPlayerEntityFeature.GROUPING
    | MediaPlayerEntityFeature.VOLUME_MUTE
    | MediaPlayerEntityFeature.TURN_ON
    | MediaPlayerEntityFeature.TURN_OFF
)

_PROXY_FEATURES = (
    MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.STOP
    | MediaPlayerEntityFeature.NEXT_TRACK
    | MediaPlayerEntityFeature.PREVIOUS_TRACK
    | MediaPlayerEntityFeature.SEEK
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    hub: AudioHub = runtime.hub
    async_add_entities(
        [
            StreamMediaPlayer(entry, coord, runtime.hub_device_id)
            for coord in hub.all_streams()
        ]
    )


class StreamMediaPlayer(MediaPlayerEntity):
    """Represents one shared input/source grouped across amp zone media_players."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        entry: ConfigEntry,
        coordinator: StreamCoordinator,
        hub_device_id: str,
    ) -> None:
        self._entry = entry
        self._coordinator = coordinator
        source_name = coordinator.settings.source_name
        self._attr_unique_id = stream_unique_id(entry.entry_id, source_name)
        # None uses the source device name as the primary entity name
        # (media_player.airplay, not media_player.airplay_airplay).
        self._attr_name = None
        self._attr_device_info = DeviceInfo(
            identifiers={source_device_identifier(entry.entry_id, source_name)},
            via_device_id=hub_device_id,
            name=coordinator.settings.stream_name,
            manufacturer=INTEGRATION_NAME,
            model="Shared Audio Source",
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._coordinator.add_listener(self.async_write_ha_state))

    def _backing_state(self):
        entity_id = self._coordinator.settings.backing_player
        if not entity_id:
            return None
        return self.hass.states.get(entity_id)

    @property
    def state(self) -> MediaPlayerState:
        active = self._coordinator.active_zones()
        backing = self._backing_state()
        if not active:
            return MediaPlayerState.OFF
        if self._coordinator.airplay_active is True:
            return MediaPlayerState.PLAYING
        if backing is not None:
            if backing.state == "playing":
                return MediaPlayerState.PLAYING
            if backing.state == "paused":
                return MediaPlayerState.PAUSED
            if backing.state == "idle":
                return MediaPlayerState.IDLE
        return MediaPlayerState.ON

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        features = _BASE_FEATURES
        if self._coordinator.settings.volume_mode != "independent":
            features |= MediaPlayerEntityFeature.VOLUME_SET
        backing = self._backing_state()
        if backing is not None:
            raw = backing.attributes.get("supported_features", 0)
            if isinstance(raw, int):
                features |= MediaPlayerEntityFeature(raw) & _PROXY_FEATURES
        return features

    @property
    def group_members(self) -> list[str]:
        return self._coordinator.active_zones()

    @property
    def volume_level(self) -> float | None:
        return self._coordinator.master_volume()

    @property
    def is_volume_muted(self) -> bool | None:
        return self._coordinator.is_muted()

    @property
    def media_title(self) -> str | None:
        backing = self._backing_state()
        return backing.attributes.get("media_title") if backing else None

    @property
    def media_artist(self) -> str | None:
        backing = self._backing_state()
        return backing.attributes.get("media_artist") if backing else None

    @property
    def media_album_name(self) -> str | None:
        backing = self._backing_state()
        return backing.attributes.get("media_album_name") if backing else None

    @property
    def entity_picture(self) -> str | None:
        backing = self._backing_state()
        return backing.attributes.get("entity_picture") if backing else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "source_name": self._coordinator.settings.source_name,
            "backing_player": self._coordinator.settings.backing_player or None,
            "airplay_host": self._coordinator.settings.airplay_host or None,
            "airplay_active": self._coordinator.airplay_active,
            "joined_count": len(self._coordinator.active_zones()),
            "volume_mode": self._coordinator.settings.volume_mode,
            "max_volume": self._coordinator.settings.max_volume,
        }

    # -- controls -----------------------------------------------------------

    async def async_turn_on(self) -> None:
        await self._coordinator.turn_on()

    async def async_turn_off(self) -> None:
        await self._coordinator.turn_off()

    async def async_set_volume_level(self, volume: float) -> None:
        await self._coordinator.set_volume(volume, from_backing=False)

    async def async_mute_volume(self, mute: bool) -> None:
        await self._coordinator.set_mute(mute)

    async def async_join_players(self, group_members: list[str]) -> None:
        await self._coordinator.join_zones(group_members)

    async def async_unjoin_player(self) -> None:
        await self._coordinator.turn_off()

    async def _proxy_backing(self, service: str, **extra: Any) -> None:
        backing_id = self._coordinator.settings.backing_player
        if not backing_id:
            return
        await self.hass.services.async_call(
            "media_player",
            service,
            {"entity_id": backing_id, **extra},
            blocking=False,
        )

    async def async_media_play(self) -> None:
        await self._proxy_backing("media_play")

    async def async_media_pause(self) -> None:
        await self._proxy_backing("media_pause")

    async def async_media_stop(self) -> None:
        await self._proxy_backing("media_stop")

    async def async_media_next_track(self) -> None:
        await self._proxy_backing("media_next_track")

    async def async_media_previous_track(self) -> None:
        await self._proxy_backing("media_previous_track")

    async def async_media_seek(self, position: float) -> None:
        await self._proxy_backing("media_seek", seek_position=position)
