# Setup Guide — Whole Home Audio

This guide covers installing **Whole Home Audio** on top of any Home Assistant
matrix-amp integration (`monoprice`, `monoprice_custom`, `russound_rio`,
`htd`, `dayton`, etc.) and pairing it with AirPlay, Google Cast, `shairport-sync`,
or a turntable.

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

## 2. Add one entry per shared input/source

Go to **Settings → Devices & Services → Add Integration → Whole Home Audio**.
Repeat once for each input you want coordinated (for example: `AirPlay`, `Cast`,
`Vinyl`).

### Step 1 — Stream name & amp auto-fill
- **Stream name:** display name for the stream (e.g., `AirPlay`).
- **Amp integration** *(optional)*: pick your matrix-amp integration domain to
  automatically pre-fill all of its zone `media_player` entities and populate
  the input/source dropdown on the next step.

### Step 2 — Stream settings
- **Amp zone media players:** keep all zones or uncheck rooms that should not
  appear under this stream.
- **Amp input / source name:** select the matching input from the dropdown (or
  enter the exact source name exposed by your zone `media_player`s).
- **Backing media player** *(optional)*: select the real streamer feeding this
  input (e.g., an AirPlay or Cast `media_player`). Leave blank for analog
  sources like a turntable.
- **Auto-wake zones** *(optional)*: subset of the amp zones above to power on
  automatically when the backing player enters `playing` (or when `turn_on` is
  called on the stream). Leave empty to join rooms manually only.
- **Auto-sleep delay:** seconds after playback pauses/stops before powering off
  only the zones still on this stream's input (`900` = 15 minutes; `0` =
  immediate).
- **Default wake volume (`0.0–1.0`):** fallback volume when waking a room that
  does not yet have a remembered level. Once a room has been played, its last
  non-zero volume is restored automatically on future wakes.
- **Maximum allowed volume cap (`0.05–1.0`):** optional safety ceiling applied
  to wakes and coordinated volume adjustments (e.g., `0.75`).
- **Volume behavior (`volume_mode`):**
  - **Relative** *(default)*: shifts all joined rooms by the same delta,
    preserving per-room balance.
  - **Sync**: flattens all joined rooms to the same volume level.
  - **Independent**: disables coordinated volume changes so each room is
    controlled individually (hides the stream's master volume slider).
- **Create per-zone join switches:** creates one `switch` per configured zone
  for single-tap joining/leaving.
- **Power sensor** *(optional)*: pick a wattage `sensor` (e.g., a
  power-monitoring smart plug on a turntable) to open Step 3.

### Step 3 — Power sensor thresholds *(only shown if a power sensor is selected)*
- **Power ON threshold (W)** / **sustained delay (s):** wakes `wake_zones` once
  draw stays at or above the ON threshold for the delay (default `5W` / `10s`).
- **Power OFF threshold (W)** / **sustained delay (s):** powers off zones still
  on this stream's input once draw stays at or below the OFF threshold for the
  delay (default `1W` / `60s`). Must be lower than the ON threshold.

Edit any setting later via **Settings → Devices & Services → Whole Home Audio →
Configure**.

## 3. Entities & services created

For each stream entry (e.g., `AirPlay`), Home Assistant creates:
- `media_player.<stream>` — proxies playback state, metadata, and transport
  controls from the backing player; supports `media_player.join` / `unjoin` and
  coordinated volume.
- `switch.<stream>_<zone>` — one per configured zone (when enabled); turning ON
  powers on the room and switches its input, turning OFF powers it off if it is
  still on that stream. Switching a room to another stream automatically moves
  it between groups.
- `button.<stream>_all_zones_off` — powers off every amp zone configured on the
  entry.
- `whole_home_audio.unjoin` service — removes specific `zones` from a target
  stream entity in scripts/automations.

## 4. Dashboard & HomeKit / Google Home tips

- **Room-first dashboard:** put each everyday room's join switches side by side
  (`AirPlay`, `Cast`, `Vinyl`, `Off`) using standard `tile`/`button` cards, with
  your amp's native zone `media_player` entities underneath for individual room
  volume adjustments. Any rooms lit on the same source automatically share
  coordinated volume and auto-sleep.
- **Apple Home / HomeView / Google Home:** avoid bridging all individual matrix
  amp `media_player` entities (they typically appear as separate TV accessories
  without volume sliders). Instead, bridge only a small set of everyday join
  switches and `All Zones Off` into one "Music" room, and use native AirPlay or
  Cast playback controls for volume.
