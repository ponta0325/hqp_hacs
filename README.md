# HQPlayer Home Assistant Integration (HACS)

> **Note / 注意:** This integration is currently **under active development (WIP / 開発中)**. Breaking changes or protocol adjustments may occur.

Home Assistant custom integration for controlling **HQPlayer** via the **HQPlayer Control API (TCP 4321 / XML-over-TCP)**.

## Features
- **Dynamic option discovery**: Filters (1x / Nx), Shaper/Modulator, Output Mode (PCM / SDM), Sample Rate, and Matrix Profiles are fetched dynamically from HQPlayer.
- **Automatic sync**: `SelectEntity` options and current selections automatically track changes made externally or when switching output modes / reconnecting.
- **Real-time Spectrogram & L/R Level Meter**: Custom Lovelace card (`custom:hqplayer-spectrogram-card`) streaming FFT spectrum and Peak/RMS levels on demand from HQPlayer TCP port 4322 (`control_port + 1`) via Home Assistant WebSocket API.
- **Entities**:
  - `select`: Filter 1x, Filter Nx, Shaper / Modulator, Output Mode, Sample Rate, Matrix Profile
  - `number`: Volume (dB)
  - `sensor`: Playback State, Input Sample Rate, Output Sample Rate, Input Format, Output Format
  - `button`: Refresh

## Installation (HACS)
1. Add this repository as a custom repository in HACS (Category: **Integration**).
2. Install **HQPlayer** and restart Home Assistant.
3. Go to **Settings -> Devices & Services -> Add Integration -> HQPlayer** and enter your HQPlayer host and port (`4321`).

## Spectrogram & Level Meter Card
The integration automatically serves `/hqplayer_files/hqplayer-spectrogram-card.js` and loads it via `add_extra_js_url` (compatible with both Storage and YAML dashboards). After installing or updating, restart Home Assistant and perform a browser hard reload (cache clear).

Add the card to any dashboard:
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

## Dashboard Template Generator (Controls + Spectrogram)
To generate a complete Home Assistant **Sections** dashboard (`Controls` + `Spectrum & Levels` side-by-side on desktop/tablet, stacked on mobile) with your actual entity IDs automatically filled in:
1. Paste the following snippet into Home Assistant **Developer Tools -> Template**.
2. Copy the generated YAML and paste it into a dashboard's **Edit -> Raw configuration editor** (for example, after creating a new empty dashboard).

```jinja2
{%- set ents = states | selectattr('attributes.friendly_name', 'defined') | map(attribute='entity_id') | list -%}
{%- set p_state = ents | select('match', '^sensor\..*_playback_state$') | first | default('sensor.hqplayer_playback_state') -%}
{%- set in_fmt = ents | select('match', '^sensor\..*_input_format$') | first | default('sensor.hqplayer_input_format') -%}
{%- set in_rate = ents | select('match', '^sensor\..*_input_sample_rate$') | first | default('sensor.hqplayer_input_sample_rate') -%}
{%- set in_bit = ents | select('match', '^sensor\..*_input_bit_depth$') | first | default('sensor.hqplayer_input_bit_depth') -%}
{%- set out_fmt = ents | select('match', '^sensor\..*_output_format$') | first | default('sensor.hqplayer_output_format') -%}
{%- set out_rate = ents | select('match', '^sensor\..*_output_sample_rate$') | first | default('sensor.hqplayer_output_sample_rate') -%}
{%- set out_bit = ents | select('match', '^sensor\..*_output_bit_depth$') | first | default('sensor.hqplayer_output_bit_depth') -%}
{%- set apod = ents | select('match', '^sensor\..*_apodization_count$') | first | default('sensor.hqplayer_apodization_count') -%}
{%- set clips = ents | select('match', '^sensor\..*_clips_count$') | first | default('sensor.hqplayer_clips_count') -%}
{%- set mode = ents | select('match', '^select\..*_output_mode$') | first | default('select.hqplayer_output_mode') -%}
{%- set f1x = ents | select('match', '^select\..*_filter_1x$') | first | default('select.hqplayer_filter_1x') -%}
{%- set fnx = ents | select('match', '^select\..*_filter_nx$') | first | default('select.hqplayer_filter_nx') -%}
{%- set shaper = ents | select('match', '^select\..*_shaper_modulator$') | first | default('select.hqplayer_shaper_modulator') -%}
{%- set matrix = ents | select('match', '^select\..*_matrix_profile$') | first | default('select.hqplayer_matrix_profile') -%}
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
            heading: Controls
            icon: mdi:tune-vertical
          - type: markdown
            text_only: true
            grid_options:
              columns: full
            content: |-
              {{ '{%- set st = states(\'' ~ p_state ~ '\') -%}' }}
              {{ '{%- set in_fmt = states(\'' ~ in_fmt ~ '\') -%}' }}
              {{ '{%- set in_rate = states(\'' ~ in_rate ~ '\') -%}' }}
              {{ '{%- set in_bit = states(\'' ~ in_bit ~ '\') -%}' }}
              {{ '{%- set out_fmt = states(\'' ~ out_fmt ~ '\') -%}' }}
              {{ '{%- set out_rate = states(\'' ~ out_rate ~ '\') -%}' }}
              {{ '{%- set out_bit = states(\'' ~ out_bit ~ '\') -%}' }}
              {{ '{%- set apod = states(\'' ~ apod ~ '\') | int(0) -%}' }}
              {{ '{%- set clips = states(\'' ~ clips ~ '\') | int(0) -%}' }}
              {{ '{%- set st_color = \'#66bb6a\' if st == \'playing\' else (\'#ffd54f\' if st == \'paused\' else \'#9e9e9e\') -%}' }}
              {{ '{%- set in_str = \'Idle\' if in_fmt in [\'unknown\', \'unavailable\', \'none\', \'\'] else (in_fmt ~ \' \' ~ in_rate ~ \'/\' ~ in_bit) -%}' }}
              {{ '{%- set out_str = out_fmt ~ \' \' ~ out_rate ~ \'/\' ~ out_bit -%}' }}
              {{ '{%- set clips_str = \'<font color="#ff5252"><b>\' ~ clips ~ \'</b></font>\' if clips > 0 else clips -%}' }}
              {{ '{%- set apod_str = \'<font color="#ffd54f"><b>\' ~ apod ~ \'</b></font>\' if apod > 0 else apod -%}' }}
              | State | Limits / Apod | Input | Output |
              | :--- | :--- | :--- | :--- |
              | <font color="{{ '{{ st_color }}' }}"><b>{{ '{{ st | capitalize }}' }}</b></font> | {{ '{{ clips_str }}' }} / {{ '{{ apod_str }}' }} | {{ '{{ in_str }}' }} | {{ '{{ out_str }}' }} |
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
      - type: grid
        cards:
          - type: heading
            heading: Spectrum & Levels
            icon: mdi:waveform
          - type: custom:hqplayer-spectrogram-card
            title: HQPlayer Spectrum
            scale: auto
            fps: 15
            bins: 192
            min_db: -120
            max_db: 0
            height: 260
            show_levels: true
            grid_options:
              columns: full
```
