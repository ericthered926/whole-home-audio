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

## 2. Add your amplifier once

Go to **Settings → Devices & Services → Add Integration → Whole Home Audio**.
One integration entry manages all rooms and inputs on that amplifier.

### Step 1 — Select amplifier
- **Amp integration** *(recommended)*: pick your matrix-amp integration domain
  (for example `monoprice`) to automatically discover all of its zone
  `media_player` entities and all of its inputs from `source_list`. Leave blank
  to pick zone entities manually.
- **System name** *(optional)*: display name for the hub entry (defaults to your
  amp integration's name, e.g. `Monoprice`).

### Step 2 — Zones, sources & shared defaults
- **Amp zone media players:** pre-filled from your amp; uncheck any unused amp
  channels.
- **Amp inputs / sources to include:** pre-filled with every source discovered
  from your amp's `source_list`; uncheck any unused inputs.
- **Default auto-sleep delay:** seconds after backing-player playback pauses or
  stops before powering off only zones still on that source (`900` = 15 minutes;
  `0` = immediate).
- **Default wake volume (`0.0–1.0`):** fallback volume when waking a room that
  does not yet have a remembered level. Once a room has been played, its last
  non-zero volume is persisted across wakes, source changes, and Home Assistant
  restarts.
- **Maximum allowed volume cap (`0.05–1.0`):** optional safety ceiling applied
  to wakes and coordinated volume adjustments (e.g. `0.75`).
- **Volume behavior (`volume_mode`):**
  - **Relative** *(default)*: shifts all joined rooms by the same delta,
    preserving per-room balance.
  - **Sync**: flattens all joined rooms to the same volume level.
  - **Independent**: disables coordinated volume changes so each room is
    controlled individually (hides each source's master volume slider).
- **Automatically create switches for every room × every source:** OFF by
  default so Home Assistant isn't cluttered with unused room/input pairs; create
  only the exact room or room-group switches you want via **Room groups** and
  **Opt-in room/group + source switches**. Turn this ON only if you prefer a
  full matrix of per-room switches for every source.

### Step 3 — Optional per-source settings
All selected sources are ready immediately—click **Finish setup**, or choose
**Configure a source** to attach optional extras to specific inputs:
- **Display name override** *(optional)*: friendly name if your amp reports
  generic labels like `Source 1` (leave blank to keep the amp's source name).
- **Backing media player** *(optional)*: the real streamer feeding that input
  (e.g. Chromecast, Apple TV, WiiM, `shairport-sync`). Leave blank for analog
  sources like a turntable or receivers that don't expose live playback state.
- **AirPlay 2 receiver / IP address** *(optional)*: pick a discovered AirPlay 2
  receiver from the dropdown (populated via Home Assistant's Zeroconf) or enter
  a local IP address manually (e.g. `192.168.1.50`, or `ip:port` if not port
  `7000`) for an **AirPort Express 2nd Gen (firmware 7.8+)**. Whole Home Audio
  polls its RTSP `/info` `statusFlags` (`0x800`) to detect active AirPlay
  sessions directly—enabling auto-wake, auto-sleep, and `playing` state even
  when HA's `apple_tv` integration stays `idle`. *(Note: AirPort Express `/info`
  exposes active playback state, not live iPhone volume or track metadata.)*
- **Auto-wake zones** *(optional)*: subset of amp rooms to power on
  automatically when the backing player enters `playing` (or when `turn_on` is
  called on the source).
- **Auto-sleep delay override** *(optional)*: per-source override; leave blank
  to inherit the hub default.
- **Power sensor** *(optional)*: pick a wattage `sensor` (e.g. a
  power-monitoring smart plug on a turntable) to open the threshold step:
  - **Power ON threshold (W)** / **sustained delay (s):** wakes `wake_zones`
    once draw stays at or above the ON threshold for the delay (`5W` / `10s`).
  - **Power OFF threshold (W)** / **sustained delay (s):** powers off zones
    still on this source once draw stays at or below the OFF threshold for the
    delay (`1W` / `60s`). Must be lower than the ON threshold.

Edit hub settings, individual sources, **Room groups** (define reusable room
sets like *Downstairs*, *Outside*, or *All Rooms* once), or **Opt-in room/group
+ source switches** (stateful switches like *Downstairs AirPlay* or *Kitchen
Vinyl*, with auto-naming, optional volume override, and exclusive "turn off
other rooms" mode) anytime via **Settings → Devices & Services → Whole Home
Audio → Configure**. Editing a room group automatically updates every switch
linked to it, and removing a source, zone, or switch automatically cleans up
obsolete entities and devices on reload.

## 3. Entities & services created

For one amplifier hub entry (e.g. `Monoprice` with `AirPlay` and `Vinyl`), Home
Assistant creates:
- **Hub device (`Monoprice`):**
  - `button.monoprice_all_zones_off` — powers off every configured amp zone.
  - `switch.monoprice_<combo>` — one stateful switch per opt-in room/group +
    source combo you configure (shows ON when all rooms in that switch are on
    its source; turning ON joins them, turning OFF powers off whichever of them
    are still on that source).
- **One child device per enabled source (e.g. `AirPlay`, `Vinyl`):**
  - `media_player.<source>` — proxies playback state, metadata, and transport
    controls from its backing player; supports `media_player.join` / `unjoin`
    and coordinated volume.
  - `switch.<source>_<zone>` — one per configured room (when enabled); turning
    ON powers on the room and switches its input, turning OFF powers it off if
    it is still on that source. Turning ON another source's switch for the same
    room automatically moves it between groups.
- **`whole_home_audio.unjoin` service** — removes specific `zones` from a target
  source `media_player` entity in scripts/automations.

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
