# Whole Home Audio (Home Assistant Custom Integration)

Group matrix-amp zone `media_player` entities (Monoprice, Russound, Dayton, HTD, etc.)
around shared inputs/sources — no Mosquitto broker or custom serial daemon required.

## Features

- **UI setup & options wizard**: pick an amp integration (optional) to pre-fill its zone
  `media_player` entities and auto-populate the input/source dropdown from their
  `source_list`.
- **Grouped stream `media_player`**: proxies playback state, metadata, and transport
  controls from an optional backing player (AirPort Express, Chromecast Audio,
  `shairport-sync`), supports HA's native `join`/`unjoin` (`group_members`), auto-wakes
  configured rooms on playback start, and auto-sleeps only zones still on that input
  after `idle_timeout_s`.
- **Configurable volume behavior (`volume_mode`)**:
  - `relative` *(default)*: shifts all joined zones by the same delta (preserves room balance)
  - `sync`: flattens all joined zones to the same target volume
  - `independent`: leaves each zone's volume untouched
- **Per-zone volume memory & safety cap (`max_volume`)**: remembers each room's last
  positive volume across off/on cycles and enforces an optional upper ceiling (`0.05–1.0`).
- **Per-zone join switches** (optional): one tap to join or leave a room on that stream.
- **All Zones Off button** & **`whole_home_audio.unjoin` service**.
- **Optional power-sensor auto on/off**: sustained wattage thresholds for turntables
  (only shown in setup/options when a power sensor is selected).

## Install / Marketplace

This repository includes a root `hacs.json` for Home Assistant's built-in **Marketplace**
(formerly HACS, integrated into Home Assistant Core in 2026.11).

For local testing, copy `custom_components/whole_home_audio/` into your HA config's
`custom_components/` directory, restart Home Assistant, and add **Whole Home Audio**
under **Settings → Devices & Services**. See **[docs/setup.md](docs/setup.md)** for
full step-by-step configuration, entity reference, and dashboard/HomeKit tips.

Before publishing to the Marketplace catalog:
- Update `codeowners`, `documentation`, and `issue_tracker` in `manifest.json`.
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
