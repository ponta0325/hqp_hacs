/**
 * HQPlayer Status Lovelace Card
 * Displays 3-tier HQPTuner-style Signal Path (Source -> DSP -> Output) and Limits / Apod.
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

  _buildChip(st, { inline = false } = {}) {
    const valText = st && st.value ? String(st.value) : DASH;
    const isDash = valText === DASH;
    const chip = document.createElement("span");
    chip.className = [
      "chip",
      inline ? "chip-inline" : "",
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
    val.title = valText;

    chip.appendChild(lbl);
    chip.appendChild(val);
    return chip;
  }

  _makeVLink() {
    const vlink = document.createElement("div");
    vlink.className = "v-link";
    return vlink;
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
      Array.isArray(sigAttrs.stages) && sigAttrs.stages.length >= 2
        ? sigAttrs.stages
        : DORMANT_STAGES;

    const clipsRaw = r.clips && states[r.clips] ? states[r.clips].state : "0";
    const apodRaw = r.apod && states[r.apod] ? states[r.apod].state : "0";
    const clipsNum = Number.parseInt(clipsRaw ?? "0", 10) || 0;
    const apodNum = Number.parseInt(apodRaw ?? "0", 10) || 0;

    const sig = JSON.stringify({ playing, stages, clipsNum, apodNum });
    if (sig === this._lastSig) return;
    this._lastSig = sig;

    const sourceStage = stages[0];
    const outputStage = stages[stages.length - 1];
    const dspStages = stages.slice(1, -1);

    const pathEl = this.shadowRoot.querySelector(".signal-path");
    if (pathEl) {
      pathEl.className = `signal-path ${playing ? "live" : "idle"}`;
      pathEl.replaceChildren();

      // Tier 1: Source (single-line chip)
      const tier1 = document.createElement("div");
      tier1.className = "tier-row";
      tier1.appendChild(this._buildChip(sourceStage, { inline: true }));
      pathEl.appendChild(tier1);

      if (dspStages.length > 0) {
        pathEl.appendChild(this._makeVLink());

        // Tier 2: Subtly framed horizontal DSP chain
        const dspFrame = document.createElement("div");
        dspFrame.className = "dsp-frame";
        const dspChain = document.createElement("div");
        dspChain.className = "dsp-chain";
        dspStages.forEach((st, idx) => {
          if (idx > 0) {
            const hlink = document.createElement("span");
            hlink.className = "h-link";
            dspChain.appendChild(hlink);
          }
          dspChain.appendChild(this._buildChip(st));
        });
        dspFrame.appendChild(dspChain);
        pathEl.appendChild(dspFrame);

        pathEl.appendChild(this._makeVLink());
      } else {
        pathEl.appendChild(this._makeVLink());
      }

      // Tier 3: Output (single-line hero chip) + right-aligned Limits / Apod
      const tier3 = document.createElement("div");
      tier3.className = "tier-row tier-bottom";
      tier3.appendChild(this._buildChip(outputStage, { inline: true }));

      const meta = document.createElement("div");
      meta.className = "meta-strip";

      const clipsItem = document.createElement("span");
      clipsItem.className = "meta-item";
      const clipsLbl = document.createElement("span");
      clipsLbl.className = "meta-label";
      clipsLbl.textContent = "Limits";
      const clipsVal = document.createElement("span");
      clipsVal.className = `meta-val${clipsNum > 0 ? " warn-red" : ""}`;
      clipsVal.textContent = String(clipsNum);
      clipsItem.appendChild(clipsLbl);
      clipsItem.appendChild(clipsVal);

      const apodItem = document.createElement("span");
      apodItem.className = "meta-item";
      const apodLbl = document.createElement("span");
      apodLbl.className = "meta-label";
      apodLbl.textContent = "Apod";
      const apodVal = document.createElement("span");
      apodVal.className = `meta-val${apodNum > 10 ? " warn-amber" : ""}`;
      apodVal.textContent = String(apodNum);
      apodItem.appendChild(apodLbl);
      apodItem.appendChild(apodVal);

      meta.appendChild(clipsItem);
      meta.appendChild(apodItem);
      tier3.appendChild(meta);
      pathEl.appendChild(tier3);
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
          padding: 12px 14px;
        }
        .signal-path {
          display: flex;
          flex-direction: column;
          width: 100%;
          transition: opacity 0.2s ease;
        }
        .signal-path.idle {
          opacity: 0.55;
        }
        .tier-row {
          display: flex;
          align-items: center;
          min-width: 0;
        }
        .tier-bottom {
          justify-content: space-between;
          flex-wrap: wrap;
          gap: 8px 12px;
        }
        .dsp-frame {
          border: 1px solid var(--hqp-line);
          border-radius: 10px;
          padding: 7px 8px;
          background: rgba(255, 255, 255, 0.02);
          overflow-x: auto;
        }
        .dsp-chain {
          display: flex;
          align-items: stretch;
          min-width: 0;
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
        .chip-inline {
          flex-direction: row;
          align-items: baseline;
          gap: 8px;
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
        .signal-path.live .chip[data-stage="source"] {
          border-color: var(--hqp-accent);
        }
        .signal-path.live .chip-hero {
          border-color: var(--hqp-accent);
          box-shadow: 0 0 10px color-mix(in srgb, var(--hqp-accent) 28%, transparent);
        }
        .signal-path.live .chip-hero .chip-val {
          color: var(--hqp-accent);
        }
        .v-link {
          width: 2px;
          height: 12px;
          margin-left: 22px;
          background: var(--hqp-line);
          position: relative;
          overflow: hidden;
        }
        .h-link {
          flex: 1 1 10px;
          min-width: 8px;
          align-self: center;
          height: 2px;
          background: var(--hqp-line);
          position: relative;
          overflow: hidden;
        }
        .signal-path.live .v-link,
        .signal-path.live .h-link {
          background: var(--hqp-accent);
        }
        .signal-path.live .h-link::after {
          content: "";
          position: absolute;
          inset: 0;
          background: linear-gradient(
            90deg,
            transparent,
            rgba(255, 255, 255, 0.7),
            transparent
          );
          animation: signal-flow-h 6s linear infinite;
        }
        .signal-path.live .v-link::after {
          content: "";
          position: absolute;
          inset: 0;
          background: linear-gradient(
            180deg,
            transparent,
            rgba(255, 255, 255, 0.7),
            transparent
          );
          animation: signal-flow-v 3s linear infinite;
        }
        @keyframes signal-flow-h {
          from {
            transform: translateX(-100%);
          }
          to {
            transform: translateX(100%);
          }
        }
        @keyframes signal-flow-v {
          from {
            transform: translateY(-100%);
          }
          to {
            transform: translateY(100%);
          }
        }
        @media (prefers-reduced-motion: reduce) {
          .signal-path.live .h-link::after,
          .signal-path.live .v-link::after {
            display: none;
          }
        }
        .meta-strip {
          display: inline-flex;
          align-items: baseline;
          gap: 14px;
          font-variant-numeric: tabular-nums;
          margin-left: auto;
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
    description: "Displays 3-tier HQPTuner-style signal path and Limits / Apod counters.",
  });
}
