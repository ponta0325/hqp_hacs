/**
 * HQPlayer Status Lovelace Card
 * Displays HQPTuner-style Signal Path bar and compact Limits / Apod readout.
 */

const ENTITY_PATTERNS = {
  signal_path: /^sensor\..*_signal_path$/,
  clips: /^sensor\..*_clips_count$/,
  apod: /^sensor\..*_apodization_count$/,
};

const DASH = "—";
const DORMANT_STAGES = [
  { stage: "source", label: "Source", value: DASH },
  { stage: "output", label: "Output", value: DASH, hero: true },
];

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

  _updateFromHass() {
    if (!this._hass || !this._hass.states) return;
    const states = this._hass.states;

    if (!this._resolved) {
      this._resolved = this._resolveEntities(states);
    }

    const r = this._resolved;
    const sigEntity = r.signal_path ? states[r.signal_path] : null;
    const sigAttrs = (sigEntity && sigEntity.attributes) || {};
    const playing = Boolean(sigAttrs.playing);
    const stages =
      Array.isArray(sigAttrs.stages) && sigAttrs.stages.length > 0
        ? sigAttrs.stages
        : DORMANT_STAGES;

    const clipsRaw = r.clips && states[r.clips] ? states[r.clips].state : "0";
    const apodRaw = r.apod && states[r.apod] ? states[r.apod].state : "0";
    const clipsNum = Number.parseInt(clipsRaw ?? "0", 10) || 0;
    const apodNum = Number.parseInt(apodRaw ?? "0", 10) || 0;

    const sig = JSON.stringify({ playing, stages, clipsNum, apodNum });
    if (sig === this._lastSig) return;
    this._lastSig = sig;

    const pathEl = this.shadowRoot.querySelector(".signal-path");
    if (pathEl) {
      pathEl.className = `signal-path ${playing ? "live" : "idle"}`;
      pathEl.replaceChildren();

      stages.forEach((st, idx) => {
        if (idx > 0) {
          const link = document.createElement("span");
          link.className = "link";
          pathEl.appendChild(link);
        }
        const valText = st && st.value ? String(st.value) : DASH;
        const isDash = valText === DASH;
        const chip = document.createElement("span");
        chip.className = [
          "chip",
          st && st.hero ? "chip-hero" : "",
          isDash ? "chip-dash" : "",
        ]
          .filter(Boolean)
          .join(" ");
        if (st && st.stage) {
          chip.dataset.stage = String(st.stage);
        }

        const lbl = document.createElement("span");
        lbl.className = "chip-label";
        lbl.textContent = st && st.label ? String(st.label) : "";

        const val = document.createElement("span");
        val.className = "chip-val";
        val.textContent = valText;

        chip.appendChild(lbl);
        chip.appendChild(val);
        pathEl.appendChild(chip);
      });
    }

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
  }

  _renderShell() {
    this.shadowRoot.innerHTML = `
      <style>
        :host {
          display: block;
          --hqp-accent: var(--accent-color, var(--primary-color, #4fc3f7));
          --hqp-line: var(--divider-color, rgba(255, 255, 255, 0.14));
          --hqp-surface: var(--secondary-background-color, rgba(255, 255, 255, 0.05));
          --hqp-fg: var(--primary-text-color, #e6e6e6);
          --hqp-muted: var(--secondary-text-color, #9e9e9e);
        }
        ha-card {
          overflow: hidden;
          padding: 12px 14px 10px;
          display: flex;
          flex-direction: column;
          gap: 10px;
        }
        .signal-path {
          display: flex;
          align-items: stretch;
          flex-wrap: wrap;
          gap: 6px 0;
          width: 100%;
          transition: opacity 0.2s ease;
        }
        .signal-path.idle {
          opacity: 0.55;
        }
        .chip {
          display: inline-flex;
          flex-direction: column;
          justify-content: center;
          gap: 2px;
          background: var(--hqp-surface);
          border: 1px solid var(--hqp-line);
          border-radius: 8px;
          padding: 5px 9px;
          min-width: 0;
          max-width: 100%;
        }
        .chip-label {
          font-size: 10px;
          font-weight: 600;
          letter-spacing: 0.06em;
          text-transform: uppercase;
          color: var(--hqp-muted);
          line-height: 1.2;
          white-space: nowrap;
        }
        .chip-val {
          font-size: 12.5px;
          font-weight: 600;
          color: var(--hqp-fg);
          line-height: 1.3;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .chip-dash {
          opacity: 0.65;
        }
        .chip-dash .chip-val {
          font-family: var(--code-font-family, monospace);
          font-weight: 400;
          color: var(--hqp-muted);
        }
        .signal-path.live .chip-hero {
          border-color: var(--hqp-accent);
          box-shadow: 0 0 10px color-mix(in srgb, var(--hqp-accent) 28%, transparent);
        }
        .signal-path.live .chip-hero .chip-val {
          color: var(--hqp-accent);
        }
        .link {
          flex: 1 1 10px;
          min-width: 8px;
          align-self: center;
          height: 2px;
          background: var(--hqp-line);
        }
        .signal-path.live .link {
          background: var(--hqp-accent);
          position: relative;
          overflow: hidden;
        }
        .signal-path.live .link::after {
          content: "";
          position: absolute;
          inset: 0;
          background: linear-gradient(
            90deg,
            transparent,
            rgba(255, 255, 255, 0.7),
            transparent
          );
          animation: signal-flow 6s linear infinite;
        }
        @keyframes signal-flow {
          from {
            transform: translateX(-100%);
          }
          to {
            transform: translateX(100%);
          }
        }
        @media (prefers-reduced-motion: reduce) {
          .signal-path.live .link::after {
            display: none;
          }
        }
        .meta-strip {
          display: flex;
          align-items: center;
          justify-content: flex-end;
          gap: 16px;
          padding-top: 8px;
          border-top: 1px solid var(--hqp-line);
          font-size: 12px;
          font-variant-numeric: tabular-nums;
          color: var(--hqp-muted);
        }
        .meta-item {
          display: inline-flex;
          align-items: baseline;
          gap: 6px;
        }
        .meta-label {
          font-size: 10px;
          font-weight: 600;
          letter-spacing: 0.06em;
          text-transform: uppercase;
          color: var(--hqp-muted);
        }
        .meta-val {
          font-size: 13px;
          font-weight: 600;
          color: var(--hqp-fg);
        }
        .warn-red {
          color: #ff5252;
        }
        .warn-amber {
          color: #ffd54f;
        }
      </style>
      <ha-card>
        <div class="signal-path idle"></div>
        <div class="meta-strip">
          <span class="meta-item">
            <span class="meta-label">Limits</span>
            <span class="meta-val val-clips">0</span>
          </span>
          <span class="meta-item">
            <span class="meta-label">Apod</span>
            <span class="meta-val val-apod">0</span>
          </span>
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
    description: "Displays HQPTuner-style signal path and Limits / Apod counters.",
  });
}
