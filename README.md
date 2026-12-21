# HQPlayer Home Assistant Integration (HACS)

> **Note / 注意:** This integration is currently **under active development (WIP / 開発中)**. Breaking changes or protocol adjustments may occur.

Home Assistant custom integration for controlling **HQPlayer** via the **HQPTuner REST API (default Port 8092)**, with direct **TCP 4322** streaming for real-time spectrogram and level metering.

## Features
- **HQPTuner-backed control & state**: Filters (1x / Nx), Shaper/Modulator, Output Mode (PCM / SDM), Matrix Profiles, Playback Filter, Volume, **Configuration Profiles**, and **Live Presets** are synchronized with HQPTuner (`GET /api/config`, `/api/livepresets`, `/api/state`, `/api/status`, `/api/enumerations`).
- **Instant apply**: Changing any `select` entity or `number` (Volume) calls the HQPTuner API immediately—no staging or Apply button required.
- **Real-time Spectrogram & L/R Level Meter**: Custom Lovelace card (`custom:hqplayer-spectrogram-card`) streaming FFT spectrum and Peak/RMS levels on demand directly from HQPlayer TCP port `4322` via Home Assistant WebSocket API.
- **Live Status Card**: Custom Lovelace card (`custom:hqplayer-status-card`) showing State, Limits / Apod, Input/Output formats, and active Filter & Modulator.
- **Entities**:
  - `select`: Configuration Profile, Live Preset, Output Mode, Filter 1x, Filter Nx, Shaper / Modulator, Matrix Profile, Playback Filter
  - `number`: Volume (dB)
  - `sensor`: Playback State, Input Sample Rate, Output Sample Rate, Input Format, Output Format, Active Filter, Active Shaper, Apodization Count, Clips Count, Configuration Profile
  - `button`: Refresh

## Installation (HACS)
1. Add this repository as a custom repository in HACS (Category: **Integration**).
2. Install **HQPlayer** and restart Home Assistant.
3. Go to **Settings -> Devices & Services -> Add Integration -> HQPlayer** and enter your **HQPTuner URL/host** and **port** (`8092`), optional username/password (needed only for login-gated HQPTuner builds), and optional Spectrogram host/port (defaults to HQPTuner host / `4322`).

## Custom Cards (Status & Spectrogram)
The integration automatically serves `/hqplayer_files/hqplayer-status-card.js` and `/hqplayer_files/hqplayer-spectrogram-card.js` via `add_extra_js_url` (compatible with both Storage and YAML dashboards). After installing or updating, restart Home Assistant and perform a browser hard reload (cache clear).

### Status Card
```yaml
type: custom:hqplayer-status-card
```

### Spectrogram & Level Meter Card
```yaml
type: custom:hqplayer-spectrogram-card
title: HQPlayer Spectrogram
palette: hqplayer  # hqplayer or inferno
scale: auto        # auto (log <= 48kHz, linear > 48kHz), log, or linear
fps: 15            # 1..30
bins: 384          # 32..1025
min_db: auto       # auto (scales by bit depth) or fixed dB (e.g. -120)
max_db: 0
height: 180        # 80..480
show_nyquist: true # Show base/sub-band Nyquist markers
show_levels: true  # Show L/R Peak & RMS level meters
```

## Dashboard Template Generator (Status + Spectrogram | Controls)
To generate a complete Home Assistant **Sections** dashboard (left column: `Status & Spectrogram`, right column: `Controls` on desktop/tablet, stacked on mobile) with your actual entity IDs automatically filled in:
1. Paste the following snippet into Home Assistant **Developer Tools -> Template**.
2. Copy the generated YAML and paste it into a dashboard's **Edit -> Raw configuration editor** (for example, after creating a new empty dashboard).

```jinja2
{%- set ents = integration_entities('hqplayer') | list -%}
{%- set cfg_profile = ents | select('match', '^select\..*_configuration_profile$') | first | default('') -%}
{%- set cfg_profile_sensor = ents | select('match', '^sensor\..*_configuration_profile$') | first | default('') -%}
{%- set live_preset = ents | select('match', '^select\..*_live_preset$') | first | default('') -%}
{%- set mode = ents | select('match', '^select\..*_output_mode$') | first | default('select.hqplayer_output_mode') -%}
{%- set f1x = ents | select('match', '^select\..*_filter_1x$') | first | default('select.hqplayer_filter_1x') -%}
{%- set fnx = ents | select('match', '^select\..*_filter_nx$') | first | default('select.hqplayer_filter_nx') -%}
{%- set shaper = ents | select('match', '^select\..*_shaper_modulator$') | first | default('select.hqplayer_shaper_modulator') -%}
{%- set matrix = ents | select('match', '^select\..*_matrix_profile$') | first | default('select.hqplayer_matrix_profile') -%}
{%- set junk = ents | select('match', '^select\..*_playback_filter$') | first | default('select.hqplayer_playback_filter') -%}
{%- set vol = ents | select('match', '^number\..*_volume$') | first | default('number.hqplayer_volume') -%}
{%- set refresh_btn = ents | select('match', '^button\..*_refresh$') | first | default('button.hqplayer_refresh') -%}
views:
  - title: HQPlayer
    path: hqplayer
    type: sections
    max_columns: 2
    sections:
      - type: grid
        cards:
          - type: heading
            heading: Status & Spectrogram
            icon: mdi:waveform
          {%- if cfg_profile_sensor %}
            badges:
              - type: entity
                entity: {{ cfg_profile_sensor }}
                icon: mdi:cog-outline
                show_state: true
                show_icon: true
          {%- endif %}
          - type: custom:hqplayer-status-card
            grid_options:
              columns: full
          - type: custom:hqplayer-spectrogram-card
            title: HQPlayer Spectrogram
            palette: hqplayer
            scale: auto
            fps: 15
            bins: 384
            min_db: auto
            max_db: 0
            height: 360
            show_nyquist: true
            show_levels: true
            grid_options:
              columns: full
      - type: grid
        cards:
          - type: heading
            heading: Controls
            icon: mdi:tune-vertical
            badges:
              - type: button
                icon: mdi:refresh
                text: Refresh
                tap_action:
                  action: perform-action
                  perform_action: button.press
                  target:
                    entity_id: {{ refresh_btn }}
          {%- if cfg_profile %}
          - type: tile
            entity: {{ cfg_profile }}
            name: Profile
            icon: mdi:cog-outline
            hide_state: true
            vertical: false
            features_position: inline
            grid_options:
              columns: full
            features:
              - type: select-options
          {%- endif %}
          {%- if live_preset %}
          - type: tile
            entity: {{ live_preset }}
            name: Live Preset
            icon: mdi:lightning-bolt-outline
            hide_state: true
            vertical: false
            features_position: inline
            grid_options:
              columns: full
            features:
              - type: select-options
          {%- endif %}
          - type: tile
            entity: {{ mode }}
            name: Output Mode
            icon: mdi:swap-horizontal
            hide_state: true
            vertical: false
            features_position: inline
            grid_options:
              columns: full
            features:
              - type: select-options
          - type: tile
            entity: {{ vol }}
            name: Volume
            vertical: false
            features_position: inline
            grid_options:
              columns: full
            features:
              - type: numeric-input
                style: slider
            visibility:
              - condition: state
                entity: {{ vol }}
                state_not: unavailable
          - type: tile
            entity: {{ f1x }}
            name: Filter 1x
            hide_state: true
            vertical: false
            features_position: inline
            grid_options:
              columns: full
            features:
              - type: select-options
          - type: tile
            entity: {{ fnx }}
            name: Filter Nx
            hide_state: true
            vertical: false
            features_position: inline
            grid_options:
              columns: full
            features:
              - type: select-options
          - type: tile
            entity: {{ shaper }}
            name: Shaper / Modulator
            hide_state: true
            vertical: false
            features_position: inline
            grid_options:
              columns: full
            features:
              - type: select-options
          - type: tile
            entity: {{ matrix }}
            name: Matrix
            hide_state: true
            vertical: false
            features_position: inline
            grid_options:
              columns: full
            features:
              - type: select-options
          - type: tile
            entity: {{ junk }}
            name: Playback Filter
            hide_state: true
            vertical: false
            features_position: inline
            grid_options:
              columns: full
            features:
              - type: select-options
```
