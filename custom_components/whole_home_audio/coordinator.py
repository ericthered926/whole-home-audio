"""Core stream-grouping coordinator (no direct Home Assistant imports).

Injects a minimal ``HaAdapter`` so all grouping, relative-delta volume,
auto-wake/sleep, and smart-plug debounce logic runs cleanly in unit tests
without requiring Home Assistant Core.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from .airplay import parse_airplay_host, probe_airplay_active
from .mixer import ProportionalMixer

_LOGGER = logging.getLogger(__name__)

# Wait before trying again to turn off rooms the amp did not turn off
_SLEEP_RETRY_S = 30.0
_OFF_STATES = frozenset({"off", "unavailable", "unknown", ""})
_INACTIVE_BACKING_STATES = frozenset({"paused", "idle", "off", "standby", "unavailable", "unknown", ""})


@dataclass(frozen=True)
class EntitySnapshot:
    state: str
    attributes: dict[str, Any] = field(default_factory=dict)


class HaAdapter(Protocol):
    def get_state(self, entity_id: str) -> EntitySnapshot | None: ...
    async def call_service(self, domain: str, service: str, data: dict[str, Any]) -> None: ...


@dataclass(frozen=True)
class StreamSettings:
    stream_name: str
    source_name: str
    zone_entities: tuple[str, ...]
    backing_player: str = ""
    airplay_host: str = ""
    airplay_poll_s: float = 3.0
    wake_zones: tuple[str, ...] = ()
    idle_timeout_s: float = 900.0
    startup_volume: float = 0.35
    max_volume: float = 1.0
    volume_mode: str = "relative"  # "relative" | "sync" | "independent"
    create_join_switches: bool = False
    power_sensor: str = ""
    power_on_watts: float = 5.0
    power_off_watts: float = 1.0
    power_on_debounce_s: float = 10.0
    power_off_debounce_s: float = 60.0
    power_on_delay_s: float = 0.25


class StreamCoordinator:
    """Coordinates amp zone media_players around one shared input/source."""

    def __init__(
        self,
        settings: StreamSettings,
        adapter: HaAdapter,
        *,
        lock: asyncio.Lock | None = None,
        airplay_probe: Callable[[str, int], Awaitable[bool | None]] | None = None,
    ) -> None:
        self.settings = settings
        self.adapter = adapter
        self.mixer = ProportionalMixer(max_volume=settings.max_volume)
        self._lock = lock if lock is not None else asyncio.Lock()
        self._last_backing_volume: float | None = None
        self._idle_task: asyncio.Task | None = None
        self._plug_state = "unknown"
        self._plug_applied: str | None = None
        self._plug_task: asyncio.Task | None = None
        self._airplay_probe = (
            airplay_probe if airplay_probe is not None else probe_airplay_active
        )
        self._airplay_active: bool | None = None
        self._airplay_failures = 0
        # Rooms the amp did not wake yet, tried again while AirPlay is active
        self._wake_pending: list[str] = []
        self._airplay_task: asyncio.Task | None = None
        self._listeners: list[Callable[[], None]] = []

    # -- listeners & lifecycle ----------------------------------------------

    def add_listener(self, callback: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(callback)

        def _remove() -> None:
            if callback in self._listeners:
                self._listeners.remove(callback)

        return _remove

    def notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    async def shutdown(self) -> None:
        for task in (self._idle_task, self._plug_task, self._airplay_task):
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._idle_task = None
        self._plug_task = None
        self._airplay_task = None

    @property
    def airplay_active(self) -> bool | None:
        """Latest AirPlay 2 active-session flag (0x800), or None if unconfigured/unknown."""
        return self._airplay_active

    # -- state queries ------------------------------------------------------

    def _is_zone_on_source(self, entity_id: str) -> bool:
        snap = self.adapter.get_state(entity_id)
        if snap is None or snap.state in _OFF_STATES:
            return False
        return snap.attributes.get("source") == self.settings.source_name

    def active_zones(self) -> list[str]:
        """Configured zone entities currently powered on this stream's source."""
        return [z for z in self.settings.zone_entities if self._is_zone_on_source(z)]

    def is_zone_joined(self, entity_id: str) -> bool:
        return entity_id in self.settings.zone_entities and self._is_zone_on_source(entity_id)

    def master_volume(self) -> float | None:
        """Current representative volume (0.0..1.0) across active zones."""
        active = self.active_zones()
        if not active:
            return None
        levels: list[float] = []
        for z in active:
            lvl = self._current_zone_volume(z)
            if lvl is not None:
                levels.append(lvl)
        if not levels:
            return None
        return round(sum(levels) / len(levels), 3)

    def is_muted(self) -> bool | None:
        active = self.active_zones()
        if not active:
            return None
        muted_flags = []
        for z in active:
            snap = self.adapter.get_state(z)
            if snap is not None:
                muted_flags.append(bool(snap.attributes.get("is_volume_muted", False)))
        return all(muted_flags) if muted_flags else None

    def _current_zone_volume(self, entity_id: str) -> float | None:
        snap = self.adapter.get_state(entity_id)
        if snap is not None:
            raw = snap.attributes.get("volume_level")
            if isinstance(raw, (int, float)):
                return float(raw)
        return self.mixer.get(entity_id)

    def remember_zone_volume(self, entity_id: str) -> bool:
        """Record a zone's latest positive volume so waking restores it.

        Returns True when the remembered level changed.
        """
        if entity_id not in self.settings.zone_entities:
            return False
        snap = self.adapter.get_state(entity_id)
        if snap is None or snap.state in _OFF_STATES:
            return False
        raw = snap.attributes.get("volume_level")
        if isinstance(raw, (int, float)) and float(raw) > 0.0:
            prev = self.mixer.get(entity_id)
            self.mixer.set_level(entity_id, float(raw))
            return self.mixer.get(entity_id) != prev
        return False

    # -- zone grouping & power ----------------------------------------------

    async def join_zones(self, entity_ids: list[str] | tuple[str, ...]) -> None:
        """Power on and switch requested configured zones onto this stream's source."""
        async with self._lock:
            await self._join_zones_locked(entity_ids)

    async def _join_zones_locked(
        self,
        entity_ids: list[str] | tuple[str, ...],
        *,
        volume_override: float | None = None,
    ) -> None:
        allowed = set(self.settings.zone_entities)
        active = set(self.active_zones())
        deduped = [z for z in dict.fromkeys(entity_ids) if z in allowed]
        if not deduped:
            return
        targets = deduped if volume_override is not None else [z for z in deduped if z not in active]
        if not targets:
            return

        # Powering on makes the amp report its own level, which replaces these.
        remembered_levels = {zone: self.mixer.get(zone) for zone in targets}

        # Power on all off zones first so they share a single settle delay.
        was_off: set[str] = set()
        for zone in targets:
            snap = self.adapter.get_state(zone)
            if snap is None or snap.state in _OFF_STATES:
                was_off.add(zone)
                await self.adapter.call_service("media_player", "turn_on", {"entity_id": zone})
        if was_off and self.settings.power_on_delay_s > 0:
            await asyncio.sleep(self.settings.power_on_delay_s)

        for zone in targets:
            if zone not in active:
                await self.adapter.call_service(
                    "media_player",
                    "select_source",
                    {"entity_id": zone, "source": self.settings.source_name},
                )
            if volume_override is not None:
                vol = round(
                    min(max(0.0, float(volume_override)), self.settings.max_volume), 3
                )
                await self.adapter.call_service(
                    "media_player",
                    "volume_set",
                    {"entity_id": zone, "volume_level": vol},
                )
                self.mixer.set_level(zone, vol)
                continue

            live_vol = self._current_zone_volume(zone)
            if zone in was_off or live_vol is None:
                remembered = remembered_levels[zone]
                base_vol = (
                    remembered
                    if remembered is not None and remembered > 0.0
                    else self.settings.startup_volume
                )
                vol = round(min(max(0.0, base_vol), self.settings.max_volume), 3)
                await self.adapter.call_service(
                    "media_player",
                    "volume_set",
                    {"entity_id": zone, "volume_level": vol},
                )
                self.mixer.set_level(zone, vol)
            else:
                self.mixer.set_level(zone, live_vol)
        self.notify()

    async def unjoin_zones(self, entity_ids: list[str] | tuple[str, ...]) -> None:
        """Power off requested zones that are currently on this stream's source."""
        async with self._lock:
            await self._unjoin_zones_locked(entity_ids)

    async def _unjoin_zones_locked(self, entity_ids: list[str] | tuple[str, ...]) -> None:
        active = set(self.active_zones())
        targets = [z for z in dict.fromkeys(entity_ids) if z in active]
        for zone in targets:
            await self.adapter.call_service("media_player", "turn_off", {"entity_id": zone})
        if targets:
            self.notify()

    async def turn_on(self) -> None:
        """Wake configured ``wake_zones`` onto this stream's source."""
        async with self._lock:
            if self.settings.wake_zones:
                await self._join_zones_locked(self.settings.wake_zones)
            self.notify()

    async def turn_off(self) -> None:
        """Power down all zones currently on this stream's source."""
        async with self._lock:
            self._wake_pending = []
            await self._cancel_idle_task()
            await self._unjoin_zones_locked(self.active_zones())

    async def all_zones_off(self) -> None:
        """Power down every configured amp zone regardless of source."""
        async with self._lock:
            await self._cancel_idle_task()
            for zone in self.settings.zone_entities:
                await self.adapter.call_service("media_player", "turn_off", {"entity_id": zone})
            self.notify()

    async def set_mute(self, muted: bool) -> None:
        async with self._lock:
            for zone in self.active_zones():
                await self.adapter.call_service(
                    "media_player",
                    "volume_mute",
                    {"entity_id": zone, "is_volume_muted": muted},
                )
            self.notify()

    # -- coordinated volume -------------------------------------------------

    async def set_volume(self, level: float, *, from_backing: bool = False) -> None:
        """Apply a volume change according to ``volume_mode``.

        - ``relative``: shift active zones by the same delta (preserves balance).
        - ``sync``: set every active zone to the target volume (clamped to ``max_volume``).
        - ``independent``: ignore coordinated volume changes completely.
        """
        async with self._lock:
            await self._set_volume_locked(level, from_backing=from_backing)

    async def _set_volume_locked(self, level: float, *, from_backing: bool = False) -> None:
        if self.settings.volume_mode == "independent":
            return
        raw = max(0.0, min(1.0, float(level)))
        capped = round(min(raw, self.settings.max_volume), 3)
        active = self.active_zones()
        if not active:
            if from_backing:
                self._last_backing_volume = raw
            return

        # Keep mixer seeded from live HA state so keypad adjustments aren't lost.
        for zone in active:
            live = self._current_zone_volume(zone)
            if live is not None:
                self.mixer.set_level(zone, live)

        if from_backing:
            prev = self._last_backing_volume
            self._last_backing_volume = raw
            if prev is None:
                # First reading from backing player: establish baseline, no jump.
                return
            delta = raw - prev
            if abs(delta) < 1e-4:
                return
            if self.settings.volume_mode == "sync":
                await self._set_all_active_locked(active, capped)
                return
            await self._apply_delta_locked(active, delta)
            return

        # Explicit drag on the HA stream slider: never overwrite backing baseline.
        if self.settings.volume_mode == "sync":
            await self._set_all_active_locked(active, capped)
            return

        known = [v for z in active if (v := self.mixer.get(z)) is not None]
        current_mean = (sum(known) / len(known)) if known else capped
        delta = capped - current_mean
        if abs(delta) < 1e-4:
            return
        await self._apply_delta_locked(active, delta)

    async def _set_all_active_locked(self, active: list[str], target: float) -> None:
        for zone in active:
            self.mixer.set_level(zone, target)
            await self.adapter.call_service(
                "media_player",
                "volume_set",
                {"entity_id": zone, "volume_level": self.mixer.get(zone)},
            )
        self.notify()

    async def _apply_delta_locked(self, active: list[str], delta: float) -> None:
        updated = self.mixer.apply_delta(delta, only=set(active))
        for zone, new_level in updated.items():
            await self.adapter.call_service(
                "media_player",
                "volume_set",
                {"entity_id": zone, "volume_level": new_level},
            )
        self.notify()

    # -- backing media_player events ----------------------------------------

    async def handle_backing_state(
        self,
        old_state: str | None,
        new_state: str,
        new_volume: float | None = None,
    ) -> None:
        async with self._lock:
            was_playing = old_state == "playing"
            is_playing = new_state == "playing"

            if is_playing and not was_playing:
                await self._cancel_idle_task()
                self._last_backing_volume = (
                    max(0.0, min(1.0, float(new_volume)))
                    if isinstance(new_volume, (int, float))
                    else None
                )
                if self.settings.wake_zones:
                    await self._join_zones_locked(self.settings.wake_zones)
                self.notify()
                return

            if was_playing and new_state in _INACTIVE_BACKING_STATES:
                # The backing player can miss a stream that AirPlay still reports.
                if not self._airplay_active:
                    await self._start_idle_sleep_locked()
                self.notify()
                return

            if is_playing and isinstance(new_volume, (int, float)):
                await self._set_volume_locked(float(new_volume), from_backing=True)
            # Always notify so backing player metadata (title/artist/art) refreshes
            # even when volume is unchanged or volume_mode is "independent".
            self.notify()

    async def _start_idle_sleep_locked(self) -> None:
        await self._cancel_idle_task()
        timeout = self.settings.idle_timeout_s
        if timeout <= 0:
            await self._unjoin_zones_locked(self.active_zones())
            return
        self._idle_task = asyncio.create_task(self._idle_sleep(timeout))

    async def _idle_sleep(self, timeout: float) -> None:
        try:
            await asyncio.sleep(timeout)
            while True:
                async with self._lock:
                    try:
                        await self._unjoin_zones_locked(self.active_zones())
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.warning(
                            "Could not turn off the %s rooms, trying again: %s",
                            self.settings.source_name,
                            err,
                        )
                    else:
                        self._idle_task = None
                        return
                await asyncio.sleep(_SLEEP_RETRY_S)
        except asyncio.CancelledError:
            return

    async def _cancel_idle_task(self) -> None:
        if self._idle_task is not None and not self._idle_task.done():
            self._idle_task.cancel()
            try:
                await self._idle_task
            except asyncio.CancelledError:
                pass
        self._idle_task = None

    # -- optional power sensor hook (e.g. turntable smart plug) -------------

    async def handle_power_reading(self, raw_state: str) -> None:
        try:
            watts = float(raw_state)
        except (TypeError, ValueError):
            _LOGGER.debug("ignoring non-numeric power sensor value %r", raw_state)
            return

        if watts >= self.settings.power_on_watts:
            candidate, delay, action = "on", self.settings.power_on_debounce_s, self.turn_on
        elif watts <= self.settings.power_off_watts:
            candidate, delay, action = "off", self.settings.power_off_debounce_s, self.turn_off
        else:
            self._plug_state = "unknown"
            await self._cancel_plug_task()
            return

        if candidate == self._plug_applied:
            # Already acted on this state: cancel any opposing timer and ignore
            # periodic reports so manual overrides are respected.
            self._plug_state = candidate
            await self._cancel_plug_task()
            return

        if (
            candidate == self._plug_state
            and self._plug_task is not None
            and not self._plug_task.done()
        ):
            # Same transition already counting down; let it finish instead of
            # resetting on every periodic power report.
            return

        await self._cancel_plug_task()
        self._plug_state = candidate
        self._plug_task = asyncio.create_task(self._plug_debounced(candidate, delay, action))

    async def _plug_debounced(
        self,
        candidate: str,
        delay: float,
        action: Callable[[], Any],
    ) -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        if self._plug_state == candidate:
            self._plug_applied = candidate
            self._plug_task = None
            await action()

    async def _cancel_plug_task(self) -> None:
        if self._plug_task is not None and not self._plug_task.done():
            self._plug_task.cancel()
            try:
                await self._plug_task
            except asyncio.CancelledError:
                pass
        self._plug_task = None

    # -- optional AirPlay 2 /info active-session monitor --------------------

    def start_airplay_monitor(self) -> None:
        """Start background polling of ``airplay_host`` if configured."""
        if not self.settings.airplay_host:
            return
        if self._airplay_task is not None and not self._airplay_task.done():
            return
        try:
            host, port = parse_airplay_host(self.settings.airplay_host)
        except ValueError as err:
            _LOGGER.warning(
                "invalid airplay_host %r for %s: %s",
                self.settings.airplay_host,
                self.settings.source_name,
                err,
            )
            return
        self._airplay_task = asyncio.create_task(self._airplay_poll_loop(host, port))

    async def handle_airplay_active(self, active: bool) -> None:
        """Handle an AirPlay 2 active-session (0x800) state observation."""
        async with self._lock:
            prev = self._airplay_active
            self._airplay_active = active
            if prev is None:
                # Establish initial baseline without hijacking rooms on HA restart.
                self.notify()
                return
            if active and not prev:
                await self._cancel_idle_task()
                self._wake_pending = list(self.settings.wake_zones)
                await self._wake_pending_locked()
                self.notify()
                return
            if active and self._wake_pending:
                await self._wake_pending_locked()
                return
            if prev and not active:
                self._wake_pending = []
                backing = self.adapter.get_state(self.settings.backing_player)
                if backing is None or backing.state != "playing":
                    await self._start_idle_sleep_locked()
                self.notify()

    async def _wake_pending_locked(self) -> None:
        """Wake the pending rooms, keeping those the amp can't wake right now."""
        ready: list[str] = []
        for zone in self._wake_pending:
            snap = self.adapter.get_state(zone)
            if snap is None or snap.state != "unavailable":
                ready.append(zone)
        try:
            await self._join_zones_locked(ready)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning(
                "Could not wake the %s rooms, trying again: %s",
                self.settings.source_name,
                err,
            )
            return
        self._wake_pending = [z for z in self._wake_pending if z not in ready]

    async def _airplay_poll_loop(self, host: str, port: int) -> None:
        max_consecutive_failures = 5
        try:
            while True:
                result = await self._airplay_probe(host, port)
                if result is None:
                    self._airplay_failures += 1
                    if (
                        self._airplay_active is True
                        and self._airplay_failures >= max_consecutive_failures
                    ):
                        await self.handle_airplay_active(False)
                else:
                    self._airplay_failures = 0
                    try:
                        await self.handle_airplay_active(result)
                    except Exception:  # noqa: BLE001
                        # Keep polling, the next stream has to wake rooms again
                        _LOGGER.exception("Error handling the AirPlay state")
                await asyncio.sleep(max(0.01, self.settings.airplay_poll_s))
        except asyncio.CancelledError:
            return


@dataclass(frozen=True)
class RoomGroupSettings:
    """Named reusable group of amp zones (e.g. Downstairs, Outside, All Rooms)."""

    group_id: str
    name: str
    zone_entities: tuple[str, ...]


@dataclass(frozen=True)
class PresetSettings:
    """One opt-in stateful switch pairing a source with a room group and/or rooms."""

    preset_id: str
    name: str
    source_name: str
    zone_entities: tuple[str, ...]
    group_id: str = ""
    volume: float | None = None
    exclusive: bool = False


@dataclass(frozen=True)
class HubSettings:
    """Settings for one multi-zone amp hub managing multiple shared sources."""

    hub_name: str
    zone_entities: tuple[str, ...]
    streams: tuple[StreamSettings, ...]
    room_groups: tuple[RoomGroupSettings, ...] = ()
    presets: tuple[PresetSettings, ...] = ()


class AudioHub:
    """Manages all enabled sources for a single multi-zone amp entry.

    Shares one ``asyncio.Lock`` across all source coordinators so commands to
    serial/network matrix amps are strictly ordered, persists remembered room
    volumes via an optional callback, and provides hub-level ``all_zones_off``
    and preset activation actions.
    """

    def __init__(
        self,
        settings: HubSettings,
        adapter: HaAdapter,
        *,
        on_volumes_changed: Callable[[], None] | None = None,
    ) -> None:
        self.settings = settings
        self.adapter = adapter
        self._lock = asyncio.Lock()
        self._on_volumes_changed = on_volumes_changed
        self._remembered_volumes: dict[str, float] = {}
        self.streams: dict[str, StreamCoordinator] = {
            stream_cfg.source_name: StreamCoordinator(
                stream_cfg, adapter, lock=self._lock
            )
            for stream_cfg in settings.streams
        }
        self.room_groups: dict[str, RoomGroupSettings] = {
            group.group_id: group for group in settings.room_groups
        }
        self.presets: dict[str, PresetSettings] = {
            preset.preset_id: preset for preset in settings.presets
        }

    def all_streams(self) -> list[StreamCoordinator]:
        return list(self.streams.values())

    def all_room_groups(self) -> list[RoomGroupSettings]:
        return list(self.room_groups.values())

    def all_presets(self) -> list[PresetSettings]:
        return list(self.presets.values())

    def get_stream(self, source_name: str) -> StreamCoordinator | None:
        return self.streams.get(source_name)

    def is_preset_active(self, preset_id: str) -> bool:
        """Return True when every zone in the preset is currently on its source."""
        preset = self.presets.get(preset_id)
        if preset is None or not preset.zone_entities:
            return False
        stream = self.streams.get(preset.source_name)
        if stream is None:
            return False
        return all(stream.is_zone_joined(z) for z in preset.zone_entities)

    def preset_active_zones(self, preset_id: str) -> list[str]:
        """Return the subset of a preset's zones currently on its source."""
        preset = self.presets.get(preset_id)
        if preset is None:
            return []
        stream = self.streams.get(preset.source_name)
        if stream is None:
            return []
        return [z for z in preset.zone_entities if stream.is_zone_joined(z)]

    def zone_volumes(self) -> dict[str, float]:
        """Return a JSON-serializable snapshot of remembered positive zone volumes."""
        out: dict[str, float] = dict(self._remembered_volumes)
        for coord in self.streams.values():
            for zone_id, lvl in coord.mixer.levels.items():
                if zone_id in self.settings.zone_entities and lvl > 0.0:
                    out[zone_id] = round(float(lvl), 3)
        return out

    def restore_zone_volumes(self, volumes: dict[str, Any]) -> None:
        """Seed remembered zone volumes from persistent storage (e.g. on HA boot)."""
        allowed = set(self.settings.zone_entities)
        for zone_id, raw in volumes.items():
            if zone_id not in allowed or not isinstance(raw, (int, float)):
                continue
            lvl = float(raw)
            if lvl <= 0.0:
                continue
            clamped = round(min(1.0, lvl), 3)
            self._remembered_volumes[zone_id] = clamped
            for coord in self.streams.values():
                coord.mixer.set_level(zone_id, clamped)

    def remember_zone_volume(self, entity_id: str) -> None:
        """Record a zone's latest positive volume across every stream."""
        changed = False
        for coord in self.streams.values():
            if coord.remember_zone_volume(entity_id):
                changed = True
                lvl = coord.mixer.get(entity_id)
                if lvl is not None and lvl > 0.0:
                    self._remembered_volumes[entity_id] = lvl
        if changed and self._on_volumes_changed is not None:
            self._on_volumes_changed()

    def on_zone_change(self, entity_id: str | None) -> None:
        """Handle a zone state change event across all sources."""
        if isinstance(entity_id, str):
            self.remember_zone_volume(entity_id)
        for coord in self.streams.values():
            coord.notify()

    async def activate_preset(self, preset_id: str) -> None:
        """Turn ON a preset switch: join its rooms to its source (+ optional volume/exclusive)."""
        preset = self.presets.get(preset_id)
        if preset is None:
            return
        stream = self.streams.get(preset.source_name)
        if stream is None:
            return
        async with self._lock:
            await stream._cancel_idle_task()
            target_set = set(preset.zone_entities)
            if preset.exclusive:
                for zone in self.settings.zone_entities:
                    if zone not in target_set:
                        snap = self.adapter.get_state(zone)
                        if snap is None or snap.state not in _OFF_STATES:
                            await self.adapter.call_service(
                                "media_player", "turn_off", {"entity_id": zone}
                            )
            await stream._join_zones_locked(
                preset.zone_entities,
                volume_override=preset.volume,
            )
            if preset.volume is not None and preset.volume > 0.0:
                for zone in preset.zone_entities:
                    lvl = stream.mixer.get(zone)
                    if lvl is not None and lvl > 0.0:
                        self._remembered_volumes[zone] = lvl
                        for other in self.streams.values():
                            other.mixer.set_level(zone, lvl)
                if self._on_volumes_changed is not None:
                    self._on_volumes_changed()
            for coord in self.streams.values():
                coord.notify()

    async def deactivate_preset(self, preset_id: str) -> None:
        """Turn OFF a preset switch: power off its rooms that are still on its source."""
        preset = self.presets.get(preset_id)
        if preset is None:
            return
        stream = self.streams.get(preset.source_name)
        if stream is None:
            return
        async with self._lock:
            await stream._unjoin_zones_locked(preset.zone_entities)
            for coord in self.streams.values():
                coord.notify()

    async def all_zones_off(self) -> None:
        """Cancel idle timers across all sources and power off every zone once."""
        async with self._lock:
            for coord in self.streams.values():
                coord._wake_pending = []
                await coord._cancel_idle_task()
            for zone in self.settings.zone_entities:
                await self.adapter.call_service("media_player", "turn_off", {"entity_id": zone})
            for coord in self.streams.values():
                coord.notify()

    def start_monitors(self) -> None:
        """Start background source monitors (e.g. AirPlay 2 /info polling)."""
        for coord in self.streams.values():
            coord.start_airplay_monitor()

    async def shutdown(self) -> None:
        """Cancel all timers across every source coordinator."""
        for coord in self.streams.values():
            await coord.shutdown()
