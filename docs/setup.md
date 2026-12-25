# Setup Guide — Whole Home Audio

This guide covers installing **Whole Home Audio** on top of any Home Assistant
matrix-amp integration (`monoprice`, `monoprice_custom`, `russound_rio`,
`htd`, `dayton`, etc.) and pairing its inputs with AirPlay, Google Cast,
`shairport-sync`, or a turntable.

## Prerequisites

- Your multi-zone amplifier is already configured in Home Assistant and exposes
  one `media_player` entity per room/zone supporting `turn_on`, `turn_off`,
  `select_source`, and `volume_set`.
- Any networked audio sources you want auto-wake, metadata, or phone volume
  mirroring for (AirPort Express / Apple TV, Chromecast Audio, `shairport-sync`,
  etc.) are added as `media_player` entities in Home Assistant.

## 1. Install the integration

- **Marketplace (Home Assistant 2026.11+):** open **Settings → Marketplace →
  Custom repositories**, add this repository URL as an integration, install
  **Whole Home Audio**, and restart Home Assistant.
- **Manual install:** copy `custom_components/whole_home_audio/` into
  `/config/custom_components/whole_home_audio/` and restart Home Assistant.

## 2. Add your amplifier

Go to **Settings → Devices & Services → Add Integration → Whole Home Audio**, pick
your amplifier's integration, and deselect the rooms and sources you don't use. One
entry manages all rooms and inputs of that amplifier.

- **Volume for rooms without a remembered level:** used the first time a room turns
  on. After that it returns to its last level, also after a restart.
- **Highest volume allowed:** applies when rooms turn on and to the group volume.

## 3. Optional settings

Open **Configure** on the integration:

- **Set up a source**
  - **AirPlay receiver or IP address:** an AirPort Express (2nd generation, firmware
    7.8+) is asked every few seconds whether someone streams to it. Reserve its
    address in the router, it stops working if the address changes. It does not share
    the phone's volume or track information.
  - **Rooms to turn on when playback starts**
  - **Turn rooms off after playback stops:** `0` is immediately. Use a few minutes, so
    a pause doesn't turn rooms off.
  - **Media player:** the streamer connected to this input (Chromecast, WiiM,
    `shairport-sync`, ...). Its track info is shown, and rooms follow its volume.
- **Room groups:** rooms used together, like *Downstairs*. Changing a group changes
  every preset switch using it.
- **Preset switches:** play a source in a group and/or single rooms.

To turn on rooms with a turntable, use an automation that calls
`media_player.turn_on` for the source's player when a smart plug reports power.

## 4. Entities

- `media_player.<source>` for each source
- `switch.<hub>_<preset>` for each preset switch: on while all its rooms play its
  source. Turning it off leaves rooms alone that play something else.
- `button.<hub>_all_zones_off`

## 5. Apple Home / Google Home

Bridge the preset switches and the All Zones Off button instead of the amp's own
media players, which show up as separate TVs.
