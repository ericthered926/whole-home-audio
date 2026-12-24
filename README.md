# Whole Home Audio (Home Assistant Custom Integration)

Group matrix-amp zone `media_player` entities (Monoprice, Russound, Dayton, HTD, etc.)
around shared inputs/sources — no Mosquitto broker or custom serial daemon required.

Each configured stream creates:
- **Grouped stream `media_player`**: proxies playback state/metadata/controls from an
  optional backing player (AirPort Express, Chromecast Audio, `shairport-sync`), supports
  HA's native `join`/`unjoin` (`group_members`), applies **relative-delta volume** across
  joined zones (preserving room balance), auto-wakes configured rooms on playback start,
  and auto-sleeps only zones still on that input after an idle timeout.
- **Per-zone join switches** (optional): one tap to join or leave a room on that stream.
- **All Zones Off button**: turns off every amp zone configured for that stream entry.
- **`whole_home_audio.unjoin` service**: removes one or more zones from a stream from scripts/automations.
- **Optional power-sensor auto on/off**: sustained wattage thresholds for turntables.

## Install / Marketplace

This repository includes a root `hacs.json` for Home Assistant's built-in **Marketplace**
(formerly HACS, integrated into Home Assistant Core in 2026.11).

Before publishing to the Marketplace catalog:
- Update `codeowners`, `documentation`, and `issue_tracker` in `manifest.json`.
- Add `custom_components/whole_home_audio/brand/icon.png`.
- Tag a GitHub release matching `manifest.json`'s `version`.

For local testing, copy `custom_components/whole_home_audio/` into your HA config's
`custom_components/` directory, restart Home Assistant, and add **Whole Home Audio**
under **Settings → Devices & Services**.

## Renaming this integration

To change the domain/display name later, update these 4 places:
1. Folder: `custom_components/<domain>/`
2. `manifest.json`: `"domain"` and `"name"`
3. `const.py`: `DOMAIN` and `INTEGRATION_NAME`
4. `hacs.json`: `"name"` (and UI titles in `strings.json` / `translations/en.json`)
