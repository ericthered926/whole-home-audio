"""Unit tests for the Whole Home Audio HA integration core logic."""
from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path
from typing import Any

# Load the pure-Python modules without executing HA-dependent __init__.py.
_PKG_DIR = Path(__file__).resolve().parent.parent / "custom_components" / "whole_home_audio"
if "whole_home_audio" not in sys.modules:
    _pkg = types.ModuleType("whole_home_audio")
    _pkg.__path__ = [str(_PKG_DIR)]  # type: ignore[attr-defined]
    sys.modules["whole_home_audio"] = _pkg

from whole_home_audio.coordinator import (  # noqa: E402
    EntitySnapshot,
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
        stream_name="AirPlay",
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


async def test_power_sensor_debounce_wakes_and_sleeps():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "off")
    coord = StreamCoordinator(
        _settings(
            source_name="Vinyl",
            backing_player="",
            wake_zones=("media_player.kitchen",),
            power_sensor="sensor.turntable_power",
            power_on_watts=5.0,
            power_off_watts=1.0,
            power_on_debounce_s=0.03,
            power_off_debounce_s=0.03,
        ),
        ha,
    )

    # Fluctuating reading resets timer -> stays off before delay completes
    await coord.handle_power_reading("8.0")
    await asyncio.sleep(0.01)
    await coord.handle_power_reading("2.0")  # between thresholds cancels
    await asyncio.sleep(0.05)
    assert ha.get_state("media_player.kitchen").state == "off"

    # Sustained ON
    await coord.handle_power_reading("9.0")
    await asyncio.sleep(0.06)
    assert ha.get_state("media_player.kitchen").attributes["source"] == "Vinyl"

    # Sustained OFF
    await coord.handle_power_reading("0.4")
    await asyncio.sleep(0.06)
    assert ha.get_state("media_player.kitchen").state == "off"
    await coord.shutdown()


async def test_all_zones_off_and_mute():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.3)
    ha.set_state("media_player.back_porch", "on", source="Vinyl", volume_level=0.5)
    ha.set_state("media_player.master_bedroom", "off")
    coord = StreamCoordinator(_settings(), ha)

    await coord.set_mute(True)
    assert ha.get_state("media_player.kitchen").attributes["is_volume_muted"] is True
    assert ha.get_state("media_player.back_porch").attributes.get("is_volume_muted") is None

    await coord.all_zones_off()
    for zone in ZONES:
        assert ha.get_state(zone).state == "off"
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


async def test_volume_mode_sync_flattens_active_zones():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.50)
    ha.set_state("media_player.back_porch", "on", source="AirPlay", volume_level=0.20)
    ha.set_state("media_player.master_bedroom", "on", source="Vinyl", volume_level=0.70)
    coord = StreamCoordinator(_settings(volume_mode="sync"), ha)

    await coord.set_volume(0.45, from_backing=False)
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.45
    assert ha.get_state("media_player.back_porch").attributes["volume_level"] == 0.45
    assert ha.get_state("media_player.master_bedroom").attributes["volume_level"] == 0.70
    await coord.shutdown()


async def test_volume_mode_independent_leaves_zones_alone():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.50)
    ha.set_state("media_player.back_porch", "on", source="AirPlay", volume_level=0.20)
    coord = StreamCoordinator(_settings(volume_mode="independent"), ha)

    await coord.set_volume(0.80, from_backing=False)
    await coord.handle_backing_state("playing", "playing", new_volume=0.90)
    assert ha.calls == []
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.50
    assert ha.get_state("media_player.back_porch").attributes["volume_level"] == 0.20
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

    # Sync mode respects max_volume too.
    coord_sync = StreamCoordinator(
        _settings(volume_mode="sync", max_volume=0.50),
        ha,
    )
    await coord_sync.set_volume(0.90, from_backing=False)
    assert ha.get_state("media_player.kitchen").attributes["volume_level"] == 0.50
    await coord.shutdown()
    await coord_sync.shutdown()


def test_mixer_respects_custom_max_volume():
    mixer = ProportionalMixer(max_volume=0.70)
    mixer.set_level("kitchen", 0.60)
    assert mixer.apply_delta(0.25, only={"kitchen"}) == {"kitchen": 0.70}


async def test_backing_metadata_update_notifies_even_without_volume_change():
    ha = FakeHaAdapter()
    ha.set_state("media_player.kitchen", "on", source="AirPlay", volume_level=0.40)
    coord = StreamCoordinator(_settings(volume_mode="independent"), ha)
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
