"""Unit tests for the Whole Home Audio HA integration core logic."""
from __future__ import annotations

import asyncio
import plistlib
import sys
import types
from pathlib import Path
from typing import Any

import pytest

# Load the pure-Python modules without executing HA-dependent __init__.py.
_PKG_DIR = Path(__file__).resolve().parent.parent / "custom_components" / "whole_home_audio"
if "whole_home_audio" not in sys.modules:
    _pkg = types.ModuleType("whole_home_audio")
    _pkg.__path__ = [str(_PKG_DIR)]  # type: ignore[attr-defined]
    sys.modules["whole_home_audio"] = _pkg

from whole_home_audio.airplay import (  # noqa: E402
    parse_airplay_host,
    preferred_address,
    probe_airplay_active,
)
from whole_home_audio.const import (  # noqa: E402
    all_zones_off_unique_id,
    hub_device_identifier,
    preset_switch_unique_id,
    source_device_identifier,
    stream_unique_id,
)
from whole_home_audio.coordinator import (  # noqa: E402
    AudioHub,
    EntitySnapshot,
    HubSettings,
    PresetSettings,
    RoomGroupSettings,
    StreamCoordinator,
    StreamSettings,
)
from whole_home_audio.mixer import ProportionalMixer  # noqa: E402


class FakeHaAdapter:
    """In-memory HA state store + service call recorder."""

    def __init__(self) -> None:
        self.states: dict[str, EntitySnapshot] = {}
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def set_state(self, entity_id: str, state: str, **attrs: Any) -> None:
        self.states[entity_id] = EntitySnapshot(state=state, attributes=dict(attrs))

    def get_state(self, entity_id: str) -> EntitySnapshot | None:
        return self.states.get(entity_id)

    async def call_service(self, domain: str, service: str, data: dict[str, Any]) -> None:
        self.calls.append((domain, service, dict(data)))
        eid = data["entity_id"]
        cur = self.states.get(eid, EntitySnapshot("off", {}))
        attrs = dict(cur.attributes)
        if domain == "media_player":
            if service == "turn_on":
                self.states[eid] = EntitySnapshot("on", attrs)
            elif service == "turn_off":
                self.states[eid] = EntitySnapshot("off", attrs)
            elif service == "select_source":
                attrs["source"] = data["source"]
                self.states[eid] = EntitySnapshot(cur.state, attrs)
            elif service == "volume_set":
                attrs["volume_level"] = data["volume_level"]
                self.states[eid] = EntitySnapshot(cur.state, attrs)
            elif service == "volume_mute":
                attrs["is_volume_muted"] = data["is_volume_muted"]
                self.states[eid] = EntitySnapshot(cur.state, attrs)


ZONES = (
    "media_player.kitchen",
    "media_player.back_porch",
    "media_player.master_bedroom",
)


def _settings(**overrides: Any) -> StreamSettings:
    defaults: dict[str, Any] = dict(
        source_name="AirPlay",
        zone_entities=ZONES,
        backing_player="media_player.airplay_source",
        wake_zones=("media_player.kitchen", "media_player.back_porch"),
        idle_timeout_s=0.0,
        startup_volume=0.35,
        power_on_delay_s=0.0,
    )
    defaults.update(overrides)
    return StreamSettings(**defaults)


def test_mixer_preserves_balance_and_respects_only_filter():
    mixer = ProportionalMixer()
    mixer.set_level("a", 0.5)
    mixer.set_level("b", 0.25)
    mixer.set_level("other", 0.8)
    out = mixer.apply_delta(0.1, only={"a", "b"})
    assert out == {"a": 0.6, "b": 0.35}
    assert mixer.get("other") == 0.8


def test_mixer_clamps_bounds():
    mixer = ProportionalMixer()
    mixer.set_level("low", 0.05)
    mixer.set_level("high", 0.95)
    assert mixer.apply_delta(-0.2, only={"low"}) == {"low": 0.0}
    assert mixer.apply_delta(0.2, only={"high"}) == {"high": 1.0}


async def test_join_and_unjoin_zones():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "off")
    ha.set_state("media_player.back_porch", "on", source="Vinyl", volume_level=0.5)
    ha.set_state("media_player.master_bedroom", "on", source="Vinyl", volume_level=0.4)
    coord = StreamCoordinator(_settings(), ha)

    await coord.join_zones(["media_player.kitchen", "media_player.back_porch"])
    assert coord.active_zones() == ["media_player.kitchen", "media_player.back_porch"]
    # Kitchen was off -> turned on + startup volume
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.35
    # Back Porch was already on Vinyl -> switched source, kept existing volume
    assert ha.get_state("media_player.back_porch").attributes["volume_level"] == 0.5
    # Master Bedroom untouched
    assert ha.get_state("media_player.master_bedroom").attributes["source"] == "Vinyl"

    await coord.unjoin_zones(["media_player.kitchen"])
    assert coord.active_zones() == ["media_player.back_porch"]
    assert ha.get_state("media_player.kitchen").state == "off"
    await coord.shutdown()


async def test_backing_auto_wake_relative_volume_and_sleep():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "off")
    ha.set_state("media_player.back_porch", "off")
    ha.set_state("media_player.master_bedroom", "on", source="Vinyl", volume_level=0.6)
    coord = StreamCoordinator(_settings(idle_timeout_s=0.0), ha)

    # Playing starts -> wakes wake_zones, records baseline volume (no jump)
    await coord.handle_backing_state("idle", "playing", new_volume=0.4)
    assert coord.active_zones() == ["media_player.kitchen", "media_player.back_porch"]
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.35

    # Manually adjust Kitchen louder than Back Porch (balance = +0.15)
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.50)
    ha.set_state("media_player.back_porch", "on", source="AirPlay", volume_level=0.35)

    # Backing volume +0.10 -> both AirPlay zones shift +0.10; Vinyl zone untouched
    await coord.handle_backing_state("playing", "playing", new_volume=0.50)
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.60
    assert ha.get_state("media_player.back_porch").attributes["volume_level"] == 0.45
    assert ha.get_state("media_player.master_bedroom").attributes["volume_level"] == 0.6

    # Playback stops -> auto-sleeps only AirPlay zones
    await coord.handle_backing_state("playing", "paused", new_volume=0.50)
    assert ha.get_state("media_player.kitchen").state == "off"
    assert ha.get_state("media_player.back_porch").state == "off"
    assert ha.get_state("media_player.master_bedroom").state == "on"
    await coord.shutdown()


async def test_backing_first_volume_sets_baseline_without_jump():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.25)
    coord = StreamCoordinator(_settings(), ha)

    await coord.set_volume(0.80, from_backing=True)
    assert ha.calls == []
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.25

    await coord.set_volume(0.70, from_backing=True)
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.15
    await coord.shutdown()


async def test_user_slider_drag_moves_from_current_average():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.40)
    ha.set_state("media_player.back_porch", "on", source="AirPlay", volume_level=0.20)
    coord = StreamCoordinator(_settings(), ha)

    # Mean is 0.30 -> dragging to 0.45 shifts both by +0.15
    await coord.set_volume(0.45, from_backing=False)
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.55
    assert ha.get_state("media_player.back_porch").attributes["volume_level"] == 0.35
    await coord.shutdown()


async def test_idle_timer_cancelled_by_resume():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.35)
    coord = StreamCoordinator(_settings(idle_timeout_s=0.05), ha)

    await coord.handle_backing_state("playing", "paused")
    await coord.handle_backing_state("paused", "playing", new_volume=0.35)
    await asyncio.sleep(0.1)
    assert ha.get_state("media_player.kitchen").state == "on"
    await coord.shutdown()


async def test_mute_only_affects_rooms_on_the_source():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.3)
    ha.set_state("media_player.back_porch", "on", source="Vinyl", volume_level=0.5)
    ha.set_state("media_player.master_bedroom", "off")
    coord = StreamCoordinator(_settings(), ha)

    await coord.set_mute(True)
    assert ha.get_state("media_player.kitchen").attributes["is_volume_muted"] is True
    assert ha.get_state("media_player.back_porch").attributes.get("is_volume_muted") is None

    await coord.shutdown()


async def test_join_dedupes_and_delays_only_when_zone_was_off():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "off")
    ha.set_state("media_player.back_porch", "on", source="Vinyl", volume_level=0.5)
    coord = StreamCoordinator(_settings(power_on_delay_s=0.02), ha)

    await coord.join_zones([
        "media_player.kitchen",
        "media_player.kitchen",
        "media_player.back_porch",
    ])
    turn_ons = [c for c in ha.calls if c[1] == "turn_on"]
    selects = [c for c in ha.calls if c[1] == "select_source"]
    assert len(turn_ons) == 1
    assert [c[2]["entity_id"] for c in selects] == [
        "media_player.kitchen",
        "media_player.back_porch",
    ]
    await coord.shutdown()


async def test_join_restores_remembered_zone_volume():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.22)
    ha.set_state("media_player.back_porch", "on", source="AirPlay", volume_level=0.58)
    coord = StreamCoordinator(_settings(startup_volume=0.35), ha)

    coord.remember_zone_volume("media_player.kitchen")
    coord.remember_zone_volume("media_player.back_porch")

    # Zero volume must not overwrite remembered non-zero level or wake silently.
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.0)
    coord.remember_zone_volume("media_player.kitchen")

    # Turn both zones off and rejoin: each restores its own remembered volume.
    ha.set_state("media_player.kitchen", "off")
    ha.set_state("media_player.back_porch", "off")
    await coord.join_zones(["media_player.kitchen", "media_player.back_porch"])
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.22
    assert ha.get_state("media_player.back_porch").attributes["volume_level"] == 0.58

    # Never-remembered zone falls back to startup_volume.
    ha.set_state("media_player.master_bedroom", "off")
    await coord.join_zones(["media_player.master_bedroom"])
    assert ha.get_state("media_player.master_bedroom").attributes["volume_level"] == 0.35
    await coord.shutdown()


async def test_max_volume_caps_wake_and_master_volume():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.80)
    coord = StreamCoordinator(
        _settings(startup_volume=0.85, max_volume=0.65),
        ha,
    )
    # Remembered 0.80 is clamped to max_volume=0.65 when waking.
    coord.remember_zone_volume("media_player.kitchen")
    ha.set_state("media_player.kitchen", "off")
    await coord.join_zones(["media_player.kitchen"])
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.65

    # Dragging above max_volume is clamped to 0.65.
    await coord.set_volume(0.95, from_backing=False)
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.65

    await coord.shutdown()


def test_mixer_respects_custom_max_volume():
    mixer = ProportionalMixer(max_volume=0.70)
    mixer.set_level("kitchen", 0.60)
    assert mixer.apply_delta(0.25, only={"kitchen"}) == {"kitchen": 0.70}


async def test_backing_metadata_update_notifies_even_without_volume_change():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.40)
    coord = StreamCoordinator(_settings(), ha)
    notifications = 0

    def _on_notify() -> None:
        nonlocal notifications
        notifications += 1

    coord.add_listener(_on_notify)
    await coord.handle_backing_state("playing", "playing", new_volume=0.40)
    assert notifications == 1
    await coord.shutdown()


async def test_slider_drag_and_backing_volume_keep_separate_baselines():
    """Regression: dragging HA slider must not collide with backing-player baseline."""
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "off")
    ha.set_state("media_player.back_porch", "off")
    coord = StreamCoordinator(_settings(startup_volume=0.35), ha)

    # Backing player starts at 0.80; zones wake at 0.35.
    await coord.handle_backing_state("idle", "playing", new_volume=0.80)
    assert coord.master_volume() == 0.35

    # User drags HA slider up from 0.35 -> 0.45 (+0.10), must NOT mute.
    await coord.set_volume(0.45, from_backing=False)
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.45
    assert ha.get_state("media_player.back_porch").attributes["volume_level"] == 0.45

    # Next phone volume tap (0.80 -> 0.85, +0.05) applies pure +0.05 delta.
    await coord.handle_backing_state("playing", "playing", new_volume=0.85)
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.50
    assert ha.get_state("media_player.back_porch").attributes["volume_level"] == 0.50
    await coord.shutdown()


async def test_backing_delta_works_above_max_volume_cap():
    """Regression: turning phone down from 0.80 -> 0.70 must work even when max_volume=0.65."""
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.50)
    coord = StreamCoordinator(_settings(max_volume=0.65), ha)

    await coord.handle_backing_state("playing", "playing", new_volume=0.80)  # baseline
    await coord.handle_backing_state("playing", "playing", new_volume=0.70)  # -0.10
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.40
    await coord.shutdown()


async def test_concurrent_backing_events_serialized_during_power_on_delay():
    """Regression: volume event arriving during turn_on delay waits for join to finish."""
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "off")
    coord = StreamCoordinator(
        _settings(
            wake_zones=("media_player.kitchen",),
            startup_volume=0.35,
            power_on_delay_s=0.03,
        ),
        ha,
    )

    t1 = asyncio.create_task(coord.handle_backing_state("idle", "playing", new_volume=0.50))
    await asyncio.sleep(0.005)
    t2 = asyncio.create_task(coord.handle_backing_state("playing", "playing", new_volume=0.60))
    await asyncio.gather(t1, t2)

    assert ha.get_state("media_player.kitchen").attributes["source"] == "AirPlay"
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.45
    await coord.shutdown()


async def test_join_batches_turn_on_with_single_settle_delay():
    import time

    ha = FakeHaAdapter()
    for zone in ZONES:
        ha.set_state(zone, "off")
    coord = StreamCoordinator(_settings(power_on_delay_s=0.04), ha)

    start = time.monotonic()
    await coord.join_zones(ZONES)
    elapsed = time.monotonic() - start

    # All 3 turn_on calls happen before the first select_source, sharing one delay.
    services = [c[1] for c in ha.calls]
    assert services[:3] == ["turn_on", "turn_on", "turn_on"]
    assert services[3] == "select_source"
    assert elapsed < 0.10  # single ~0.04s sleep, well below 3 * 0.04s = 0.12s
    await coord.shutdown()


async def test_join_unjoin_filtering_and_empty_wake_zones():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "off")
    ha.set_state("media_player.back_porch", "on", source="Vinyl", volume_level=0.4)
    ha.set_state("media_player.unconfigured", "off")
    coord = StreamCoordinator(_settings(wake_zones=()), ha)

    # Empty wake_zones: turn_on is a safe no-op.
    await coord.turn_on()
    assert ha.calls == []

    # Unconfigured zone is ignored by join_zones.
    await coord.join_zones(["media_player.unconfigured"])
    assert ha.calls == []

    # unjoin_zones ignores off zones and zones on another source.
    await coord.unjoin_zones(["media_player.kitchen", "media_player.back_porch"])
    assert ha.calls == []
    assert ha.get_state("media_player.back_porch").state == "on"
    await coord.shutdown()


async def test_master_volume_and_is_muted_queries():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "off")
    ha.set_state("media_player.back_porch", "off")
    coord = StreamCoordinator(_settings(), ha)

    assert coord.master_volume() is None
    assert coord.is_muted() is None

    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.20, is_volume_muted=True)
    ha.set_state("media_player.back_porch", "on", source="AirPlay", volume_level=0.50, is_volume_muted=False)
    assert coord.master_volume() == 0.35
    assert coord.is_muted() is False

    ha.set_state("media_player.back_porch", "on", source="AirPlay", volume_level=0.50, is_volume_muted=True)
    assert coord.is_muted() is True
    await coord.shutdown()


async def test_shutdown_cancels_active_timers_and_listener_unsubscribe():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.35)
    coord = StreamCoordinator(
        _settings(idle_timeout_s=0.05),
        ha,
    )

    events = 0
    unsub = coord.add_listener(lambda: None)
    def _inc() -> None:
        nonlocal events
        events += 1
    unsub_inc = coord.add_listener(_inc)

    coord.notify()
    assert events == 1
    unsub_inc()
    unsub()
    coord.notify()
    assert events == 1

    # Arm the idle timer, then shut down before it fires.
    await coord.handle_backing_state("playing", "paused")
    await coord.shutdown()
    await asyncio.sleep(0.08)
    assert ha.get_state("media_player.kitchen").state == "on"


async def test_audio_hub_multi_source_switching_and_shared_volume_memory():
    ha = FakeHaAdapter()
    for zone in ZONES:
        ha.set_state(zone, "off")

    hub = AudioHub(
        HubSettings(
            hub_name="Monoprice",
            zone_entities=ZONES,
            streams=(
                _settings(source_name="Source 1"),
                _settings(
                    source_name="Source 2",
                    backing_player="",
                    wake_zones=("media_player.kitchen",),
                ),
            ),
        ),
        ha,
    )
    airplay = hub.get_stream("Source 1")
    vinyl = hub.get_stream("Source 2")
    assert airplay is not None and vinyl is not None

    airplay_notifies = 0
    vinyl_notifies = 0
    airplay.add_listener(lambda: None)

    def _inc_airplay() -> None:
        nonlocal airplay_notifies
        airplay_notifies += 1

    def _inc_vinyl() -> None:
        nonlocal vinyl_notifies
        vinyl_notifies += 1

    airplay.add_listener(_inc_airplay)
    vinyl.add_listener(_inc_vinyl)

    # Join Kitchen to AirPlay, adjust its volume to 0.48, and record via hub.
    await airplay.join_zones(["media_player.kitchen"])
    assert airplay.is_zone_joined("media_player.kitchen")
    assert not vinyl.is_zone_joined("media_player.kitchen")

    ha.set_state("media_player.kitchen", "on", source="Source 1", volume_level=0.48)
    hub.on_zone_change("media_player.kitchen")
    assert airplay_notifies >= 1 and vinyl_notifies >= 1

    # Turn Kitchen off, then join it to Vinyl -> restores shared remembered 0.48!
    await airplay.unjoin_zones(["media_player.kitchen"])
    assert ha.get_state("media_player.kitchen").state == "off"

    await vinyl.join_zones(["media_player.kitchen"])
    assert vinyl.is_zone_joined("media_player.kitchen")
    assert not airplay.is_zone_joined("media_player.kitchen")
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.48

    # Switching an already-on room to AirPlay moves it out of Vinyl cleanly.
    await airplay.join_zones(["media_player.kitchen"])
    assert airplay.is_zone_joined("media_player.kitchen")
    assert not vinyl.is_zone_joined("media_player.kitchen")
    await hub.shutdown()


async def test_audio_hub_all_zones_off_and_shared_lock():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="Source 1", volume_level=0.4)
    ha.set_state("media_player.back_porch", "on", source="Source 2", volume_level=0.5)
    ha.set_state("media_player.master_bedroom", "off")

    hub = AudioHub(
        HubSettings(
            hub_name="Monoprice",
            zone_entities=ZONES,
            streams=(
                _settings(
                    source_name="Source 1",
                    idle_timeout_s=0.05,
                    power_on_delay_s=0.02,
                ),
                _settings(
                    source_name="Source 2",
                    backing_player="",
                    idle_timeout_s=0.05,
                    power_on_delay_s=0.02,
                ),
            ),
        ),
        ha,
    )
    airplay = hub.get_stream("Source 1")
    vinyl = hub.get_stream("Source 2")
    assert airplay is not None and vinyl is not None
    # Both streams share the hub lock so serial amp commands never interleave.
    assert airplay._lock is vinyl._lock

    # Arm an idle timer on AirPlay, then press hub All Zones Off.
    await airplay.handle_backing_state("playing", "paused")
    await hub.all_zones_off()
    for zone in ZONES:
        assert ha.get_state(zone).state == "off"
    assert [c[1] for c in ha.calls if c[1] == "turn_off"] == [
        "turn_off",
        "turn_off",
        "turn_off",
    ]
    await hub.shutdown()


def test_registry_identifier_helpers_are_distinct():
    eid = "entry123"
    assert hub_device_identifier(eid) != source_device_identifier(eid, "Source 1")
    assert source_device_identifier(eid, "Source 1") != source_device_identifier(
        eid, "Source_1"
    )
    assert stream_unique_id(eid, "Source 1") != stream_unique_id(eid, "Source_1")
    assert all_zones_off_unique_id(eid) != stream_unique_id(eid, "all_zones_off")
    assert preset_switch_unique_id(eid, "p1") != preset_switch_unique_id(eid, "p2")
    assert preset_switch_unique_id(eid, "p1") != all_zones_off_unique_id(eid)


def test_parse_airplay_host_variants():
    assert parse_airplay_host("192.0.2.50") == ("192.0.2.50", 7000)
    assert parse_airplay_host("192.0.2.50:7001") == ("192.0.2.50", 7001)
    assert parse_airplay_host("http://airport.local:7000/info") == ("airport.local", 7000)
    assert parse_airplay_host("rtsp://airport.local/info") == ("airport.local", 7000)
    assert parse_airplay_host("[fe80::1]:7000") == ("fe80::1", 7000)
    for bad in ("", "   ", "host:99999", "host:0", "host:abc", "bad host", "[fe80::1"):
        with pytest.raises(ValueError):
            parse_airplay_host(bad)


async def test_probe_airplay_active_against_mock_rtsp_server():
    current_response = {"status": b"RTSP/1.0 200 OK", "flags": 0x4}

    async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.readuntil(b"\r\n\r\n")
            if current_response["status"] != b"RTSP/1.0 200 OK":
                writer.write(current_response["status"] + b"\r\nContent-Length: 0\r\n\r\n")
            else:
                body = plistlib.dumps(
                    {
                        "model": "AirPort10,115",
                        "sourceVersion": "366.0",
                        "statusFlags": current_response["flags"],
                    },
                    fmt=plistlib.FMT_BINARY,
                )
                hdr = (
                    b"RTSP/1.0 200 OK\r\n"
                    b"Content-Type: application/x-apple-binary-plist\r\n"
                    + f"Content-Length: {len(body)}\r\n\r\n".encode()
                )
                writer.write(hdr + body)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(_handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        assert await probe_airplay_active("127.0.0.1", port) is False
        current_response["flags"] = 0x804
        assert await probe_airplay_active("127.0.0.1", port) is True
        current_response["status"] = b"RTSP/1.0 403 Forbidden"
        assert await probe_airplay_active("127.0.0.1", port) is None

    # Closed port returns None cleanly without raising.
    assert await probe_airplay_active("127.0.0.1", port, timeout=0.5) is None


async def test_airplay_monitor_wakes_sleeps_and_tolerates_transient_errors():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "off")
    ha.set_state("media_player.back_porch", "off")
    ha.set_state("media_player.master_bedroom", "on", source="Vinyl", volume_level=0.5)

    readings: list[bool | None] = [
        False,  # initial baseline (idle)
        True,   # AirPlay starts -> wakes kitchen & back_porch
        None,   # transient glitch -> ignored, stays playing
        None,   # transient glitch -> ignored, stays playing
        False,  # AirPlay stops -> auto-sleeps only AirPlay zones
    ]
    idx = 0

    async def _fake_probe(host: str, port: int) -> bool | None:
        nonlocal idx
        val = readings[min(idx, len(readings) - 1)]
        idx += 1
        return val

    coord = StreamCoordinator(
        _settings(
            backing_player="",
            airplay_host="192.0.2.50",
            airplay_poll_s=0.01,
            idle_timeout_s=0.0,
        ),
        ha,
        airplay_probe=_fake_probe,
    )
    coord.start_airplay_monitor()

    # Wait for baseline + active transition.
    for _ in range(30):
        if coord.airplay_active is True:
            break
        await asyncio.sleep(0.01)
    assert coord.airplay_active is True
    assert coord.active_zones() == ["media_player.kitchen", "media_player.back_porch"]

    # Wait through transient errors + stop transition.
    for _ in range(50):
        if coord.airplay_active is False and ha.get_state("media_player.kitchen").state == "off":
            break
        await asyncio.sleep(0.01)
    assert coord.airplay_active is False
    assert ha.get_state("media_player.kitchen").state == "off"
    assert ha.get_state("media_player.back_porch").state == "off"
    assert ha.get_state("media_player.master_bedroom").state == "on"
    await coord.shutdown()


async def test_airplay_monitor_consecutive_failures_trigger_idle_sleep():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.4)

    readings: list[bool | None] = [True, None, None, None, None, None]
    idx = 0

    async def _fake_probe(host: str, port: int) -> bool | None:
        nonlocal idx
        val = readings[min(idx, len(readings) - 1)]
        idx += 1
        return val

    coord = StreamCoordinator(
        _settings(
            backing_player="",
            airplay_host="192.0.2.50",
            airplay_poll_s=0.01,
            idle_timeout_s=0.0,
        ),
        ha,
        airplay_probe=_fake_probe,
    )
    coord.start_airplay_monitor()
    for _ in range(50):
        if coord.airplay_active is False:
            break
        await asyncio.sleep(0.01)
    assert coord.airplay_active is False
    assert ha.get_state("media_player.kitchen").state == "off"
    await coord.shutdown()


async def test_audio_hub_volume_persistence_roundtrip():
    ha1 = FakeHaAdapter()
    ha1.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.28)
    ha1.set_state("media_player.back_porch", "on", source="Vinyl", volume_level=0.62)
    ha1.set_state("media_player.master_bedroom", "off")

    saves = 0

    def _on_save() -> None:
        nonlocal saves
        saves += 1

    hub1 = AudioHub(
        HubSettings(
            hub_name="Monoprice",
            zone_entities=ZONES,
            streams=(
                _settings(source_name="AirPlay"),
                _settings(source_name="Vinyl", backing_player=""),
            ),
        ),
        ha1,
        on_volumes_changed=_on_save,
    )
    hub1.remember_zone_volume("media_player.kitchen")
    hub1.remember_zone_volume("media_player.back_porch")
    assert saves == 2

    # Unchanged reading does not trigger redundant storage writes.
    hub1.remember_zone_volume("media_player.kitchen")
    assert saves == 2

    saved_snapshot = hub1.zone_volumes()
    assert saved_snapshot == {
        "media_player.kitchen": 0.28,
        "media_player.back_porch": 0.62,
    }
    await hub1.shutdown()

    # Simulate HA restart: all zones are OFF; restore persisted snapshot + ignore junk.
    ha2 = FakeHaAdapter()
    for zone in ZONES:
        ha2.set_state(zone, "off")
    hub2 = AudioHub(
        HubSettings(
            hub_name="Monoprice",
            zone_entities=ZONES,
            streams=(
                _settings(source_name="AirPlay", max_volume=0.55),
                _settings(
                    source_name="Vinyl",
                    backing_player="",
                    max_volume=0.55,
                ),
            ),
        ),
        ha2,
    )
    hub2.restore_zone_volumes(
        {
            **saved_snapshot,
            "media_player.unconfigured": 0.9,
            "media_player.master_bedroom": 0.0,
        }
    )

    # Kitchen restores 0.28; Back Porch restores 0.62 clamped to max_volume=0.55;
    # Master Bedroom (never saved) falls back to startup_volume=0.35.
    await hub2.get_stream("AirPlay").join_zones(ZONES)
    assert ha2.get_state("media_player.kitchen").attributes["volume_level"] == 0.28
    assert ha2.get_state("media_player.back_porch").attributes["volume_level"] == 0.55
    assert ha2.get_state("media_player.master_bedroom").attributes["volume_level"] == 0.35
    await hub2.shutdown()


async def test_audio_hub_preset_switches_state_groups_exclusive_and_deactivate():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "off")
    ha.set_state("media_player.back_porch", "on", source="AirPlay", volume_level=0.50)
    ha.set_state("media_player.master_bedroom", "on", source="Vinyl", volume_level=0.45)

    saves = 0

    def _on_save() -> None:
        nonlocal saves
        saves += 1

    hub = AudioHub(
        HubSettings(
            hub_name="Monoprice",
            zone_entities=ZONES,
            streams=(
                _settings(
                    source_name="AirPlay",
                    idle_timeout_s=0.05,
                    max_volume=0.65,
                ),
                _settings(
                    source_name="Vinyl",
                    backing_player="",
                    max_volume=0.65,
                ),
            ),
            room_groups=(
                RoomGroupSettings(
                    group_id="g_all",
                    name="All Rooms",
                    zone_entities=ZONES,
                ),
                RoomGroupSettings(
                    group_id="g_main",
                    name="Main Living",
                    zone_entities=("media_player.kitchen", "media_player.back_porch"),
                ),
            ),
            presets=(
                PresetSettings(
                    preset_id="all_airplay",
                    name="All Rooms AirPlay",
                    source_name="AirPlay",
                    zone_entities=ZONES,
                    group_id="g_all",
                    volume=None,
                    exclusive=False,
                ),
                PresetSettings(
                    preset_id="dinner_vinyl",
                    name="Main Living Vinyl",
                    source_name="Vinyl",
                    zone_entities=("media_player.kitchen", "media_player.back_porch"),
                    group_id="g_main",
                    volume=0.80,  # capped by max_volume=0.65
                    exclusive=True,
                ),
            ),
        ),
        ha,
        on_volumes_changed=_on_save,
    )

    # Initially only back_porch is on AirPlay -> all_airplay is NOT active (ALL semantics).
    assert hub.is_preset_active("all_airplay") is False
    assert hub.preset_active_zones("all_airplay") == ["media_player.back_porch"]
    assert hub.is_preset_active("dinner_vinyl") is False

    # Arm AirPlay idle sleep timer, then turn ON All Rooms AirPlay -> cancels timer + joins all.
    airplay = hub.get_stream("AirPlay")
    await airplay.handle_backing_state("playing", "paused")
    await hub.activate_preset("all_airplay")
    await asyncio.sleep(0.08)
    assert hub.is_preset_active("all_airplay") is True
    assert airplay.active_zones() == list(ZONES)
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.35
    assert ha.get_state("media_player.back_porch").attributes["volume_level"] == 0.50

    # Turn ON Main Living Vinyl (exclusive + volume override 0.80 -> capped to 0.65):
    # turns OFF master_bedroom and sets kitchen & back_porch to Vinyl @ 0.65.
    await hub.activate_preset("dinner_vinyl")
    assert hub.is_preset_active("dinner_vinyl") is True
    assert hub.is_preset_active("all_airplay") is False
    assert ha.get_state("media_player.master_bedroom").state == "off"
    assert hub.get_stream("Vinyl").active_zones() == [
        "media_player.kitchen",
        "media_player.back_porch",
    ]
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.65
    assert ha.get_state("media_player.back_porch").attributes["volume_level"] == 0.65
    assert saves >= 1
    assert hub.zone_volumes()["media_player.kitchen"] == 0.65

    # Switch back_porch to AirPlay -> dinner_vinyl flips OFF; turning dinner_vinyl OFF
    # powers down only kitchen (still on Vinyl) and leaves back_porch (on AirPlay) running!
    await airplay.join_zones(["media_player.back_porch"])
    assert hub.is_preset_active("dinner_vinyl") is False
    await hub.deactivate_preset("dinner_vinyl")
    assert ha.get_state("media_player.kitchen").state == "off"
    assert ha.get_state("media_player.back_porch").state == "on"
    assert ha.get_state("media_player.back_porch").attributes["source"] == "AirPlay"
    await hub.shutdown()


def test_ha_state_change_listeners_are_decorated_with_callback():
    """Regression: plain functions passed to async_track_state_change_event run in
    HA's executor thread pool, causing RuntimeError on async_write_ha_state."""
    import ast

    init_path = _PKG_DIR / "__init__.py"
    tree = ast.parse(init_path.read_text())
    func_decorators: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            decs = {
                d.id if isinstance(d, ast.Name) else getattr(d, "attr", "")
                for d in node.decorator_list
            }
            func_decorators[node.name] = decs

    listener_names: list[str] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "async_track_state_change_event"
            and len(node.args) >= 3
            and isinstance(node.args[2], ast.Name)
        ):
            listener_names.append(node.args[2].id)

    assert listener_names, "expected at least one async_track_state_change_event call"
    for name in listener_names:
        assert "callback" in func_decorators.get(name, set()), (
            f"{name} passed to async_track_state_change_event must be decorated with @callback"
        )


def test_device_info_uses_via_device_id_and_manifest_keys_sorted():
    """Regression: HA 2026+ deprecates DeviceInfo(via_device=...) in favor of via_device_id,
    and hassfest requires manifest.json keys after domain/name to be sorted."""
    import ast
    import json

    for py_path in sorted(_PKG_DIR.glob("*.py")):
        tree = ast.parse(py_path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    assert kw.arg != "via_device", (
                        f"{py_path.name} uses deprecated via_device= instead of via_device_id="
                    )

    manifest = json.loads((_PKG_DIR / "manifest.json").read_text())
    keys = list(manifest.keys())
    assert keys[:2] == ["domain", "name"]
    assert keys[2:] == sorted(keys[2:])


class FlakyAdapter(FakeHaAdapter):
    """Fails service calls, or ignores them for unavailable zones like HA does."""

    failing = False

    async def call_service(self, domain: str, service: str, data: dict[str, Any]) -> None:
        if self.failing:
            raise RuntimeError("amplifier did not answer")
        cur = self.states.get(data["entity_id"])
        if cur is not None and cur.state == "unavailable":
            return
        await super().call_service(domain, service, data)


async def _until(condition) -> None:
    for _ in range(200):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


@pytest.mark.parametrize("unavailable", [False, True])
async def test_airplay_wake_is_retried_after_amp_failure(unavailable):
    ha = FlakyAdapter()
    for zone in ZONES:
        ha.set_state(zone, "off")
    active = False

    async def _probe(host: str, port: int) -> bool:
        return active

    coord = StreamCoordinator(
        _settings(airplay_host="192.0.2.50", airplay_poll_s=0.01), ha, airplay_probe=_probe
    )
    coord.start_airplay_monitor()
    await _until(lambda: coord.airplay_active is False)
    if unavailable:
        ha.set_state("media_player.kitchen", "unavailable")
    else:
        ha.failing = True
    active = True
    await _until(lambda: coord.airplay_active is True)
    await asyncio.sleep(0.05)
    assert not coord.is_zone_joined("media_player.kitchen")

    ha.failing = False
    ha.set_state("media_player.kitchen", "off")
    await _until(lambda: len(coord.active_zones()) == 2)

    # Once woken, a room turned off by hand stays off while the stream goes on
    await ha.call_service("media_player", "turn_off", {"entity_id": "media_player.kitchen"})
    await asyncio.sleep(0.05)
    assert coord.active_zones() == ["media_player.back_porch"]
    await coord.shutdown()


async def test_turning_off_cancels_the_wake_retry():
    ha = FlakyAdapter()
    ha.set_state("media_player.kitchen", "unavailable")
    ha.set_state("media_player.back_porch", "off")
    coord = StreamCoordinator(_settings(), ha)
    await coord.handle_airplay_active(False)
    await coord.handle_airplay_active(True)
    await coord.turn_off()
    ha.set_state("media_player.kitchen", "off")
    await coord.handle_airplay_active(True)
    assert coord.active_zones() == []


async def test_idle_sleep_is_retried_after_amp_failure(monkeypatch):
    monkeypatch.setattr("whole_home_audio.coordinator._SLEEP_RETRY_S", 0.01)
    ha = FlakyAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.3)
    coord = StreamCoordinator(_settings(idle_timeout_s=0.01), ha)
    ha.failing = True
    await coord.handle_backing_state("playing", "idle")
    await asyncio.sleep(0.05)
    assert coord.is_zone_joined("media_player.kitchen")
    ha.failing = False
    await _until(lambda: not coord.is_zone_joined("media_player.kitchen"))
    await coord.shutdown()


async def test_rooms_stay_on_until_airplay_and_backing_player_both_stop():
    ha = FakeHaAdapter()
    ha.set_state("media_player.airplay_source", "idle")
    coord = StreamCoordinator(_settings(), ha)
    await coord.handle_airplay_active(False)
    await coord.handle_airplay_active(True)
    await coord.handle_backing_state("playing", "idle")
    assert len(coord.active_zones()) == 2
    ha.set_state("media_player.airplay_source", "playing")
    await coord.handle_airplay_active(False)
    assert len(coord.active_zones()) == 2
    ha.set_state("media_player.airplay_source", "idle")
    await coord.handle_backing_state("playing", "idle")
    assert coord.active_zones() == []


@pytest.mark.parametrize(("remembered", "expected"), [(None, 0.35), (0.5, 0.5)])
async def test_wake_volume_when_amp_reports_its_own_level_on_power_on(remembered, expected):
    hub: AudioHub | None = None

    class ReportingAdapter(FakeHaAdapter):
        async def call_service(self, domain, service, data) -> None:
            await super().call_service(domain, service, data)
            if service == "turn_on":
                self.set_state(data["entity_id"], "on", source="Vinyl", volume_level=0.79)
            hub.on_zone_change(data["entity_id"])

    ha = ReportingAdapter()
    ha.set_state("media_player.kitchen", "off")
    hub = AudioHub(HubSettings(hub_name="Hub", zone_entities=ZONES, streams=(_settings(),)), ha)
    if remembered:
        hub.restore_zone_volumes({"media_player.kitchen": remembered})
    await hub.get_stream("AirPlay").join_zones(["media_player.kitchen"])
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == expected
    assert hub.zone_volumes()["media_player.kitchen"] == expected


def test_preferred_address_skips_link_local():
    # A 2nd gen AirPort Express announces both, link-local first
    assert preferred_address(["169.254.2.181", "192.0.2.50"]) == "192.0.2.50"
    assert preferred_address(["169.254.2.181"]) == "169.254.2.181"
    assert preferred_address(["fe80::1%2", "2001:db8::1"]) == "2001:db8::1"


def _load_config_flow(monkeypatch: pytest.MonkeyPatch):
    """Load config_flow.py with lightweight HA/voluptuous stubs (no HA Core needed)."""
    import importlib.util

    class _Marker:
        def __init__(self, key: str, **kwargs: Any) -> None:
            self.schema = key
            self.kwargs = kwargs

    class _Schema:
        def __init__(self, schema: dict[Any, Any]) -> None:
            self.schema = schema

    vol_mod = types.ModuleType("voluptuous")
    vol_mod.Schema = _Schema  # type: ignore[attr-defined]
    vol_mod.Optional = _Marker  # type: ignore[attr-defined]
    vol_mod.Required = _Marker  # type: ignore[attr-defined]

    class _ConfigFlow:
        def __init_subclass__(cls, **kwargs: Any) -> None:
            super().__init_subclass__()

    class _OptionsFlow:
        pass

    class _Selector:
        def __init__(self, config: Any = None) -> None:
            self.config = config

    class _SelectorConfig(dict):
        pass

    ha_mod = types.ModuleType("homeassistant")
    ce_mod = types.ModuleType("homeassistant.config_entries")
    ce_mod.ConfigFlow = _ConfigFlow  # type: ignore[attr-defined]
    ce_mod.OptionsFlow = _OptionsFlow  # type: ignore[attr-defined]
    core_mod = types.ModuleType("homeassistant.core")
    core_mod.HomeAssistant = object  # type: ignore[attr-defined]
    helpers_mod = types.ModuleType("homeassistant.helpers")
    er_mod = types.ModuleType("homeassistant.helpers.entity_registry")
    sel_mod = types.ModuleType("homeassistant.helpers.selector")
    for name in ("EntitySelector", "NumberSelector", "SelectSelector", "TextSelector"):
        setattr(sel_mod, name, type(name, (_Selector,), {}))
    for name in ("EntitySelectorConfig", "NumberSelectorConfig", "SelectSelectorConfig"):
        setattr(sel_mod, name, _SelectorConfig)
    helpers_mod.entity_registry = er_mod  # type: ignore[attr-defined]
    helpers_mod.selector = sel_mod  # type: ignore[attr-defined]
    ha_mod.config_entries = ce_mod  # type: ignore[attr-defined]
    ha_mod.core = core_mod  # type: ignore[attr-defined]
    ha_mod.helpers = helpers_mod  # type: ignore[attr-defined]

    for mod_name, mod in (
        ("voluptuous", vol_mod),
        ("homeassistant", ha_mod),
        ("homeassistant.config_entries", ce_mod),
        ("homeassistant.core", core_mod),
        ("homeassistant.helpers", helpers_mod),
        ("homeassistant.helpers.entity_registry", er_mod),
        ("homeassistant.helpers.selector", sel_mod),
    ):
        monkeypatch.setitem(sys.modules, mod_name, mod)

    spec = importlib.util.spec_from_file_location(
        "whole_home_audio.config_flow", _PKG_DIR / "config_flow.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "whole_home_audio.config_flow", module)
    spec.loader.exec_module(module)
    return module


async def test_airplay_discovery_accepts_zeroconf_kwarg_and_cancels(monkeypatch):
    """Regression: python-zeroconf fires handlers with zeroconf=..., not zc=..."""
    cf = _load_config_flow(monkeypatch)
    monkeypatch.setattr(cf, "_AIRPLAY_DISCOVERY_WAIT_S", 0.0)

    cancelled = False
    fake_zc = object()

    class _ServiceStateChange:
        Added = "Added"
        Updated = "Updated"
        Removed = "Removed"

    class _IPVersion:
        V4Only = "v4"

    class _FakeBrowser:
        def __init__(self, zc: Any, types_: list[str], handlers: list[Any]) -> None:
            # Mirror python-zeroconf Signal.fire keyword arguments synchronously.
            for handler in handlers:
                handler(
                    zeroconf=zc,
                    service_type=types_[0],
                    name="Living Room._airplay._tcp.local.",
                    state_change=_ServiceStateChange.Added,
                )

        async def async_cancel(self) -> None:
            nonlocal cancelled
            cancelled = True

    class _FakeServiceInfo:
        def __init__(self, service_type: str, service_name: str) -> None:
            self.port = 7000
            self.properties = {b"model": b"AirPort10,115"}

        async def async_request(self, zc: Any, timeout: int = 1000) -> bool:
            assert zc is fake_zc
            return True

        def parsed_addresses(self, version: Any = None) -> list[str]:
            return ["169.254.2.181", "192.0.2.50"]

    ha_comp = types.ModuleType("homeassistant.components")
    ha_zc = types.ModuleType("homeassistant.components.zeroconf")

    async def _get_instance(hass: Any) -> Any:
        return types.SimpleNamespace(zeroconf=fake_zc)

    ha_zc.async_get_async_instance = _get_instance  # type: ignore[attr-defined]
    ha_comp.zeroconf = ha_zc  # type: ignore[attr-defined]
    zc_mod = types.ModuleType("zeroconf")
    zc_mod.IPVersion = _IPVersion  # type: ignore[attr-defined]
    zc_mod.ServiceStateChange = _ServiceStateChange  # type: ignore[attr-defined]
    zc_async = types.ModuleType("zeroconf.asyncio")
    zc_async.AsyncServiceBrowser = _FakeBrowser  # type: ignore[attr-defined]
    zc_async.AsyncServiceInfo = _FakeServiceInfo  # type: ignore[attr-defined]

    for mod_name, mod in (
        ("homeassistant.components", ha_comp),
        ("homeassistant.components.zeroconf", ha_zc),
        ("zeroconf", zc_mod),
        ("zeroconf.asyncio", zc_async),
    ):
        monkeypatch.setitem(sys.modules, mod_name, mod)

    options = await cf._async_discover_airplay_options(None)
    assert cancelled is True
    assert options == [
        {"value": "192.0.2.50", "label": "Living Room — 192.0.2.50 (AirPort10,115)"}
    ]


async def test_airplay_discovery_falls_back_to_empty_on_browser_error(monkeypatch):
    cf = _load_config_flow(monkeypatch)
    monkeypatch.setattr(cf, "_AIRPLAY_DISCOVERY_WAIT_S", 0.0)

    class _BoomBrowser:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("zeroconf exploded")

    ha_comp = types.ModuleType("homeassistant.components")
    ha_zc = types.ModuleType("homeassistant.components.zeroconf")

    async def _get_instance(hass: Any) -> Any:
        return types.SimpleNamespace(zeroconf=object())

    ha_zc.async_get_async_instance = _get_instance  # type: ignore[attr-defined]
    ha_comp.zeroconf = ha_zc  # type: ignore[attr-defined]
    zc_mod = types.ModuleType("zeroconf")
    zc_mod.IPVersion = object  # type: ignore[attr-defined]
    zc_mod.ServiceStateChange = object  # type: ignore[attr-defined]
    zc_async = types.ModuleType("zeroconf.asyncio")
    zc_async.AsyncServiceBrowser = _BoomBrowser  # type: ignore[attr-defined]
    zc_async.AsyncServiceInfo = object  # type: ignore[attr-defined]

    for mod_name, mod in (
        ("homeassistant.components", ha_comp),
        ("homeassistant.components.zeroconf", ha_zc),
        ("zeroconf", zc_mod),
        ("zeroconf.asyncio", zc_async),
    ):
        monkeypatch.setitem(sys.modules, mod_name, mod)

    assert await cf._async_discover_airplay_options(None) == []


def test_source_schema_uses_text_selector_when_no_receivers_found(monkeypatch):
    cf = _load_config_flow(monkeypatch)
    sel = sys.modules["homeassistant.helpers.selector"]

    schema_empty = cf._source_schema(
        {"airplay_host": "192.0.2.50", "wake_zones": None},
        list(ZONES),
        [],
    )
    fields_empty = {k.schema: v for k, v in schema_empty.schema.items()}
    assert isinstance(fields_empty["airplay_host"], sel.TextSelector)

    schema_found = cf._source_schema(
        {"airplay_host": "192.0.2.50"},
        list(ZONES),
        [{"value": "192.0.2.99", "label": "Living Room — 192.0.2.99"}],
    )
    fields_found = {k.schema: v for k, v in schema_found.schema.items()}
    assert isinstance(fields_found["airplay_host"], sel.SelectSelector)
    assert [o["value"] for o in fields_found["airplay_host"].config["options"]] == [
        "192.0.2.50",
        "192.0.2.99",
    ]
