# Whole Home Audio (Home Assistant Custom Integration)

Group matrix-amp zone `media_player` entities (Monoprice, Russound, Dayton, HTD, etc.)
around their shared inputs/sources — no Mosquitto broker or custom serial daemon required.

## Features

- **Amp-first UI setup & options wizard**: add **Whole Home Audio** once per amplifier,
  pick your amp integration to auto-discover both its zone `media_player` entities and
  all its inputs from `source_list`, uncheck unused zones/inputs, and optionally attach
  per-source extras (backing players, auto-wake rooms, display names, power sensors).
- **Grouped source `media_player` entities**: one per enabled amp input, proxying playback
  state, metadata, and transport controls from an optional backing player (AirPort Express,
  Chromecast Audio, `shairport-sync`), supporting HA's native `join`/`unjoin`
  (`group_members`), auto-waking configured rooms on playback start, and auto-sleeping
  only zones still on that input after `idle_timeout_s`.
- **Configurable volume behavior (`volume_mode`)**:
  - `relative` *(default)*: shifts all joined zones by the same delta (preserves room balance)
  - `sync`: flattens all joined zones to the same target volume
  - `independent`: leaves each zone's volume untouched
- **Shared per-zone volume memory & safety cap (`max_volume`)**: remembers each room's
  last positive volume across off/on cycles and across source switches, and enforces an
  optional upper ceiling (`0.05–1.0`).
- **Per-zone join switches** (optional): one tap to join or leave a room on any source.
- **Single hub-level All Zones Off button** & **`whole_home_audio.unjoin` service**.
- **AirPlay 2 / AirPort Express auto-wake & auto-sleep**: optional `airplay_host` polls an
  AirPlay 2 receiver's local RTSP `/info` `statusFlags` (`0x800`), enabling automatic
  room wake/sleep and `playing` state for AirPort Express 2nd Gen (firmware 7.8+) even
  when HA's `apple_tv` integration reports `idle`.
- **Optional power-sensor auto on/off**: sustained wattage thresholds for turntables
  (only shown when a power sensor is selected on a source).

## Install / Marketplace

This repository includes a root `hacs.json` for Home Assistant's built-in **Marketplace**
(formerly HACS, integrated into Home Assistant Core in 2026.11).

For local testing, copy `custom_components/whole_home_audio/` into your HA config's
`custom_components/` directory, restart Home Assistant, and add **Whole Home Audio**
under **Settings → Devices & Services**. See **[docs/setup.md](docs/setup.md)** for
full step-by-step configuration, entity reference, and dashboard/HomeKit tips.

Before publishing to the Marketplace catalog:
- Add `custom_components/whole_home_audio/brand/icon.png`.
- Tag a GitHub release matching `manifest.json`'s `version`.

## Local verification

```bash
python3 -m venv .venv
uv pip install --python .venv/bin/python pytest pytest-asyncio pyyaml
.venv/bin/python -m pytest tests/ -q
.venv/bin/python -m py_compile custom_components/whole_home_audio/*.py
```

## Renaming this integration

To change the domain/display name later, update these places:
1. Folder: `custom_components/<domain>/`
2. `manifest.json`: `"domain"` and `"name"`
3. `const.py`: `DOMAIN` and `INTEGRATION_NAME`
4. `hacs.json`: `"name"`, `strings.json` / `translations/en.json` titles, and `services.yaml` integration selector
