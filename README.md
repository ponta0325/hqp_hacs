# HQPlayer Home Assistant Integration (HACS)

> **Note / 注意:** This integration is currently **under active development (WIP / 開発中)**. Breaking changes or protocol adjustments may occur.

Home Assistant custom integration for controlling **HQPlayer** via the **HQPlayer Control API (TCP 4321 / XML-over-TCP)**.

## Features
- **Dynamic option discovery**: Filters (1x / Nx), Shaper/Modulator, Output Mode (PCM / SDM), Sample Rate, and Matrix Profiles are fetched dynamically from HQPlayer.
- **Automatic sync**: `SelectEntity` options and current selections automatically track changes made externally or when switching output modes / reconnecting.
- **Real-time Spectrogram & L/R Level Meter**: Custom Lovelace card (`custom:hqplayer-spectrogram-card`) streaming FFT spectrum and Peak/RMS levels on demand from HQPlayer TCP port 4322 (`control_port + 1`) via Home Assistant WebSocket API.
- **Live Status Card**: Custom Lovelace card (`custom:hqplayer-status-card`) showing State, Limits / Apod, Input/Output formats, and active Filter & Modulator.
- **Entities**:
  - `select`: Filter 1x, Filter Nx, Shaper / Modulator, Output Mode, Sample Rate, Matrix Profile, Playback Filter, Configuration Profile (optional, via Port 8088)
  - `number`: Volume (dB)
  - `sensor`: Playback State, Input Sample Rate, Output Sample Rate, Input Format, Output Format, Active Filter, Active Shaper, Apodization Count, Clips Count
  - `button`: Refresh, Apply

## Installation (HACS)
1. Add this repository as a custom repository in HACS (Category: **Integration**).
2. Install **HQPlayer** and restart Home Assistant.
3. Go to **Settings -> Devices & Services -> Add Integration -> HQPlayer** and enter your HQPlayer host and port (`4321`).
4. *(Optional)* To enable **Configuration Profile** switching via HQPlayer Embedded Web UI (Port `8088`), click **Configure** on the HQPlayer integration and enter your Web UI port (`8088`), username, and password under **Web UI**.

## Custom Cards (Status & Spectrogram)
The integration automatically serves `/hqplayer_files/hqplayer-status-card.js` and `/hqplayer_files/hqplayer-spectrogram-card.js` via `add_extra_js_url` (compatible with both Storage and YAML dashboards). After installing or updating, restart Home Assistant and perform a browser hard reload (cache clear).

### Status Card
```yaml
type: custom:hqplayer-status-card
```

### Spectrogram & Level Meter Card
```yaml
type: custom:hqplayer-spectrogram-card
title: HQPlayer Spectrum
scale: auto        # auto (log <= 48kHz, linear > 48kHz), log, or linear
fps: 15            # 1..30
bins: 192          # 32..512
min_db: -120
max_db: 0
height: 180
show_levels: true  # Show L/R Peak & RMS level meters
```

## Dashboard Template Generator (Status + Spectrogram | Controls)
To generate a complete Home Assistant **Sections** dashboard (left column: `Status & Spectrum`, right column: `Controls` on desktop/tablet, stacked on mobile) with your actual entity IDs automatically filled in:
1. Paste the following snippet into Home Assistant **Developer Tools -> Template**.
2. Copy the generated YAML and paste it into a dashboard's **Edit -> Raw configuration editor** (for example, after creating a new empty dashboard).

```jinja2
{%- set ents = states | selectattr('attributes.friendly_name', 'defined') | map(attribute='entity_id') | list -%}
{%- set cfg_profile = ents | select('match', '^select\..*_configuration_profile$') | first | default('') -%}
{%- set mode = ents | select('match', '^select\..*_output_mode$') | first | default('select.hqplayer_output_mode') -%}
{%- set f1x = ents | select('match', '^select\..*_filter_1x$') | first | default('select.hqplayer_filter_1x') -%}
{%- set fnx = ents | select('match', '^select\..*_filter_nx$') | first | default('select.hqplayer_filter_nx') -%}
{%- set shaper = ents | select('match', '^select\..*_shaper_modulator$') | first | default('select.hqplayer_shaper_modulator') -%}
{%- set matrix = ents | select('match', '^select\..*_matrix_profile$') | first | default('select.hqplayer_matrix_profile') -%}
{%- set junk = ents | select('match', '^select\..*_playback_filter$') | first | default('select.hqplayer_playback_filter') -%}
{%- set vol = ents | select('match', '^number\..*_volume$') | first | default('number.hqplayer_volume') -%}
{%- set apply_btn = ents | select('match', '^button\..*_apply$') | first | default('button.hqplayer_apply') -%}
views:
  - title: HQPlayer
    path: hqplayer
    type: sections
    max_columns: 2
    sections:
      - type: grid
        cards:
          - type: heading
            heading: Status & Spectrum
            icon: mdi:waveform
          - type: custom:hqplayer-status-card
            grid_options:
              columns: full
          - type: custom:hqplayer-spectrogram-card
            title: HQPlayer Spectrum
            scale: auto
            fps: 15
            bins: 192
            min_db: -120
            max_db: 0
            height: 240
            show_levels: true
            grid_options:
              columns: full
      - type: grid
        cards:
          - type: heading
            heading: Controls
            icon: mdi:tune-vertical
          {%- if cfg_profile %}
          - type: tile
            entity: {{ cfg_profile }}
            name: Profile (Instant)
            icon: mdi:cog-outline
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
            name: Output Mode (Instant)
            icon: mdi:swap-horizontal
            hide_state: true
            vertical: false
            features_position: inline
            grid_options:
              columns: full
            features:
              - type: select-options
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
            card_mod:
              style: |
                ha-card {
                  {{ '{% if is_state_attr(config.entity, \'pending\', true) %}--primary-text-color: #ffd54f;{% endif %}' }}
                }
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
            card_mod:
              style: |
                ha-card {
                  {{ '{% if is_state_attr(config.entity, \'pending\', true) %}--primary-text-color: #ffd54f;{% endif %}' }}
                }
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
            card_mod:
              style: |
                ha-card {
                  {{ '{% if is_state_attr(config.entity, \'pending\', true) %}--primary-text-color: #ffd54f;{% endif %}' }}
                }
          - type: tile
            entity: {{ matrix }}
            name: Matrix
            icon: mdi:equalizer
            hide_state: true
            vertical: false
            features_position: inline
            grid_options:
              columns: full
            features:
              - type: select-options
            card_mod:
              style: |
                ha-card {
                  {{ '{% if is_state_attr(config.entity, \'pending\', true) %}--primary-text-color: #ffd54f;{% endif %}' }}
                }
          - type: tile
            entity: {{ junk }}
            name: Playback Filter
            icon: mdi:filter-outline
            hide_state: true
            vertical: false
            features_position: inline
            grid_options:
              columns: full
            features:
              - type: select-options
            card_mod:
              style: |
                ha-card {
                  {{ '{% if is_state_attr(config.entity, \'pending\', true) %}--primary-text-color: #ffd54f;{% endif %}' }}
                }
          - type: conditional
            conditions:
              - condition: state
                entity: {{ vol }}
                attribute: enabled
                state: true
            card:
              type: tile
              entity: {{ vol }}
              name: Volume
              vertical: false
              features_position: inline
              grid_options:
                columns: full
              features:
                - type: numeric-input
                  style: slider
          - type: tile
            entity: {{ apply_btn }}
            name: ""
            hide_state: true
            vertical: true
            tap_action:
              action: toggle
            icon_tap_action:
              action: none
            features_position: bottom
            grid_options:
              columns: full
            card_mod:
              style: |
                ha-card {
                  {{ '{% if is_state_attr(config.entity, \'enabled\', true) %}' }}
                    background: rgba(33, 150, 243, 0.25) !important;
                    border-color: #2196f3 !important;
                  {{ '{% else %}' }}
                    opacity: 0.4;
                  {{ '{% endif %}' }}
                }
```
