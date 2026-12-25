# Whole Home Audio (Home Assistant Custom Integration)

Group matrix-amp zone `media_player` entities (Monoprice, Russound, Dayton, HTD, etc.)
around their shared inputs/sources — no Mosquitto broker or custom serial daemon required.

## Features

- **One player per source**: groups the rooms playing an amp input, with `join`, group
  volume that keeps the balance between rooms, and track info and transport controls
  from an optional backing player (Chromecast, `shairport-sync`, ...).
- **Automatic rooms**: chosen rooms turn on when playback starts, and rooms still on that
  source turn off some time after it stops. Playback is noticed through the backing player
  or by asking an AirPlay 2 receiver directly, which works for an AirPort Express
  (2nd generation, firmware 7.8+).
- **Room groups and preset switches**: a switch plays a source in a group (*Downstairs*)
  and/or single rooms, optionally at a set volume or turning off all other rooms.
- **Remembered volume** for each room, also across restarts, with an upper limit.
- **All Zones Off** button and downloadable diagnostics.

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
4. `hacs.json`: `"name"`, `strings.json` / `translations/en.json` titles
