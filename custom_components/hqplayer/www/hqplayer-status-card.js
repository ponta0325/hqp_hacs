/**
 * HQPlayer Status Lovelace Card
 * Displays State, Limits / Apod, Input, Output, and active Filter & Modulator.
 */

const ENTITY_PATTERNS = {
  playback_state: /^sensor\..*_playback_state$/,
  clips: /^sensor\..*_clips_count$/,
  apod: /^sensor\..*_apodization_count$/,
  input_format: /^sensor\..*_input_format$/,
  input_sample_rate: /^sensor\..*_input_sample_rate$/,
  input_bits: /^sensor\..*_input_bit_depth$/,
  output_format: /^sensor\..*_output_format$/,
  output_sample_rate: /^sensor\..*_output_sample_rate$/,
  output_bits: /^sensor\..*_output_bit_depth$/,
  active_filter: /^sensor\..*_active_filter$/,
  active_shaper: /^sensor\..*_active_shaper$/,
  filter_1x: /^select\..*_filter_1x$/,
  shaper: /^select\..*_shaper_modulator$/,
};

const INVALID_STATES = new Set(["unknown", "unavailable", "none", ""]);

function isValidState(val) {
  return val !== undefined && val !== null && !INVALID_STATES.has(String(val));
}

function capitalize(str) {
  if (!str) return "Unknown";
  return str.charAt(0).toUpperCase() + str.slice(1);
}

function parseSampleRateHz(rateStr) {
  if (!isValidState(rateStr)) return null;
  const m = String(rateStr)
    .trim()
    .match(/^([\d.]+)\s*(mhz|khz|hz)?$/i);
  if (!m) return null;
  const num = Number.parseFloat(m[1]);
  if (!Number.isFinite(num) || num <= 0) return null;
  const unit = (m[2] || "hz").toLowerCase();
  if (unit === "mhz") return num * 1_000_000;
  if (unit === "khz") return num * 1_000;
  return num;
}

class HQPlayerStatusCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = { entities: {} };
    this._hass = null;
    this._resolved = null;
    this._lastSig = "";
  }

  static getStubConfig() {
    return {
      type: "custom:hqplayer-status-card",
    };
  }

  setConfig(config) {
    if (!config) throw new Error("Invalid configuration");
    this._config = {
      entities: config.entities && typeof config.entities === "object" ? config.entities : {},
    };
    this._resolved = null;
    this._lastSig = "";
    this._renderShell();
    if (this._hass) {
      this._updateFromHass();
    }
  }

  set hass(hass) {
    this._hass = hass;
    if (!this.shadowRoot.innerHTML) {
      this._renderShell();
    }
    this._updateFromHass();
  }

  getCardSize() {
    return 2;
  }

  _resolveEntities(states) {
    const overrides = this._config.entities || {};
    const entityIds = Object.keys(states);
    const resolved = {};

    for (const [key, pattern] of Object.entries(ENTITY_PATTERNS)) {
      if (overrides[key]) {
        resolved[key] = overrides[key];
      } else {
        resolved[key] = entityIds.find((id) => pattern.test(id)) || null;
      }
    }
    return resolved;
  }

  _getVal(states, entityId) {
    if (!entityId || !states[entityId]) return null;
    return states[entityId].state;
  }

  _updateFromHass() {
    if (!this._hass || !this._hass.states) return;
    const states = this._hass.states;

    if (!this._resolved) {
      this._resolved = this._resolveEntities(states);
    }

    const r = this._resolved;
    const vals = {
      state: this._getVal(states, r.playback_state),
      clips: this._getVal(states, r.clips),
      apod: this._getVal(states, r.apod),
      inFmt: this._getVal(states, r.input_format),
      inRate: this._getVal(states, r.input_sample_rate),
      inBits: this._getVal(states, r.input_bits),
      outFmt: this._getVal(states, r.output_format),
      outRate: this._getVal(states, r.output_sample_rate),
      outBits: this._getVal(states, r.output_bits),
      activeFilter: this._getVal(states, r.active_filter),
      activeShaper: this._getVal(states, r.active_shaper),
      fallbackFilter: this._getVal(states, r.filter_1x),
      fallbackShaper: this._getVal(states, r.shaper),
    };

    const sig = JSON.stringify(vals);
    if (sig === this._lastSig) return;
    this._lastSig = sig;

    // State
    const stRaw = isValidState(vals.state) ? String(vals.state).toLowerCase() : "unknown";
    const stEl = this.shadowRoot.querySelector(".val-state");
    if (stEl) {
      stEl.textContent = capitalize(stRaw);
      stEl.className = `cell-val val-state state-${stRaw}`;
    }

    // Limits / Apod
    const clipsNum = Number.parseInt(vals.clips ?? "0", 10) || 0;
    const apodNum = Number.parseInt(vals.apod ?? "0", 10) || 0;
    const clipsEl = this.shadowRoot.querySelector(".val-clips");
    const apodEl = this.shadowRoot.querySelector(".val-apod");
    if (clipsEl) {
      clipsEl.textContent = String(clipsNum);
      clipsEl.classList.toggle("warn-red", clipsNum > 0);
    }
    if (apodEl) {
      apodEl.textContent = String(apodNum);
      apodEl.classList.toggle("warn-amber", apodNum > 10);
    }

    // Input
    const inEl = this.shadowRoot.querySelector(".val-input");
    if (inEl) {
      if (!isValidState(vals.inFmt)) {
        inEl.textContent = "Idle";
        inEl.classList.add("muted");
      } else {
        const ratePart = isValidState(vals.inRate) ? vals.inRate : "";
        const bitsPart = isValidState(vals.inBits) ? `/${vals.inBits}` : "";
        const secondLine = `${ratePart}${bitsPart}`;
        inEl.textContent = secondLine ? `${vals.inFmt}\n${secondLine}` : vals.inFmt;
        inEl.classList.remove("muted");
      }
    }

    // Output
    const outEl = this.shadowRoot.querySelector(".val-output");
    if (outEl) {
      if (!isValidState(vals.outFmt)) {
        outEl.textContent = "—";
        outEl.classList.add("muted");
      } else {
        const ratePart = isValidState(vals.outRate) ? vals.outRate : "";
        const bitsPart = isValidState(vals.outBits) ? `/${vals.outBits}` : "";
        const secondLine = `${ratePart}${bitsPart}`;
        outEl.textContent = secondLine ? `${vals.outFmt}\n${secondLine}` : vals.outFmt;
        outEl.classList.remove("muted");
      }
    }

    // Filter
    const filterLblEl = this.shadowRoot.querySelector(".lbl-filter");
    if (filterLblEl) {
      const inHz = vals.inFmt === "PCM" ? parseSampleRateHz(vals.inRate) : null;
      filterLblEl.textContent =
        inHz !== null ? (inHz <= 48000 ? "Filter (1x)" : "Filter (Nx)") : "Filter";
    }
    const filterVal = isValidState(vals.activeFilter)
      ? vals.activeFilter
      : isValidState(vals.fallbackFilter)
      ? vals.fallbackFilter
      : "—";
    const filterEl = this.shadowRoot.querySelector(".val-filter");
    if (filterEl) {
      filterEl.textContent = filterVal;
      filterEl.classList.toggle("muted", filterVal === "—");
    }

    // Modulator / Shaper
    const shaperVal = isValidState(vals.activeShaper)
      ? vals.activeShaper
      : isValidState(vals.fallbackShaper)
      ? vals.fallbackShaper
      : "—";
    const shaperEl = this.shadowRoot.querySelector(".val-shaper");
    if (shaperEl) {
      shaperEl.textContent = shaperVal;
      shaperEl.classList.toggle("muted", shaperVal === "—");
    }
  }

  _renderShell() {
    this.shadowRoot.innerHTML = `
      <style>
        :host {
          display: block;
        }
        ha-card {
          overflow: hidden;
          padding: 0;
        }
        .status-grid {
          display: grid;
          grid-template-columns: minmax(70px, 0.7fr) minmax(80px, 0.8fr) minmax(110px, 1.2fr) minmax(130px, 1.5fr);
          width: 100%;
          border-collapse: collapse;
        }
        .cell {
          padding: 10px 12px;
          border-right: 1px solid var(--divider-color, rgba(255, 255, 255, 0.12));
          border-bottom: 1px solid var(--divider-color, rgba(255, 255, 255, 0.12));
          display: flex;
          flex-direction: column;
          justify-content: center;
          min-width: 0;
        }
        .cell.no-right {
          border-right: none;
        }
        .header-cell {
          background: rgba(255, 255, 255, 0.03);
          font-size: 12px;
          font-weight: 700;
          color: var(--primary-text-color);
          line-height: 1.3;
        }
        .value-cell {
          font-size: 13px;
          color: var(--primary-text-color);
          line-height: 1.35;
          word-break: break-word;
        }
        .val-input,
        .val-output {
          white-space: pre-line;
        }
        .dsp-row {
          display: grid;
          grid-template-columns: 1fr 1fr;
          width: 100%;
        }
        .dsp-cell {
          padding: 9px 12px;
          border-right: 1px solid var(--divider-color, rgba(255, 255, 255, 0.12));
          display: flex;
          flex-direction: column;
          gap: 2px;
          min-width: 0;
        }
        .dsp-cell:last-child {
          border-right: none;
        }
        .dsp-label {
          font-size: 11px;
          font-weight: 600;
          color: var(--secondary-text-color);
        }
        .dsp-val {
          font-size: 13px;
          font-weight: 500;
          color: var(--primary-text-color);
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .state-playing {
          color: #66bb6a;
          font-weight: 700;
        }
        .state-paused {
          color: #ffd54f;
          font-weight: 700;
        }
        .state-stopped,
        .state-unknown {
          color: #9e9e9e;
          font-weight: 700;
        }
        .warn-red {
          color: #ff5252;
          font-weight: 700;
        }
        .warn-amber {
          color: #ffd54f;
          font-weight: 700;
        }
        .muted {
          color: var(--secondary-text-color);
        }
      </style>
      <ha-card>
        <div class="status-grid">
          <div class="cell header-cell">State</div>
          <div class="cell header-cell">Limits / Apod</div>
          <div class="cell header-cell">Input</div>
          <div class="cell header-cell no-right">Output</div>

          <div class="cell value-cell"><span class="cell-val val-state state-unknown">—</span></div>
          <div class="cell value-cell"><span><span class="val-clips">0</span> / <span class="val-apod">0</span></span></div>
          <div class="cell value-cell"><span class="val-input muted">Idle</span></div>
          <div class="cell value-cell no-right"><span class="val-output muted">—</span></div>
        </div>
        <div class="dsp-row">
          <div class="dsp-cell">
            <span class="dsp-label lbl-filter">Filter</span>
            <span class="dsp-val val-filter muted">—</span>
          </div>
          <div class="dsp-cell">
            <span class="dsp-label">Modulator</span>
            <span class="dsp-val val-shaper muted">—</span>
          </div>
        </div>
      </ha-card>
    `;
  }
}

if (!customElements.get("hqplayer-status-card")) {
  customElements.define("hqplayer-status-card", HQPlayerStatusCard);
}

window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "hqplayer-status-card")) {
  window.customCards.push({
    type: "hqplayer-status-card",
    name: "HQPlayer Status Card",
    description: "Displays HQPlayer state, limits/apod, I/O formats, and active filter & modulator.",
  });
}
