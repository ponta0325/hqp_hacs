/**
 * HQPlayer Spectrogram & L/R Level Meter Lovelace Card
 * Subscribes to Home Assistant WebSocket command `hqplayer/subscribe_meter`.
 */

import "./hqplayer-status-card.js";

const HQPLAYER_STOPS = [
  [0.0, [0, 0, 0]],
  [0.14, [0, 42, 16]],
  [0.32, [0, 130, 32]],
  [0.5, [120, 210, 20]],
  [0.68, [255, 225, 20]],
  [0.84, [255, 96, 16]],
  [0.95, [255, 24, 24]],
  [1.0, [255, 240, 180]],
];

const INFERNO_STOPS = [
  [0.0, [4, 3, 14]],
  [0.14, [31, 12, 72]],
  [0.28, [85, 15, 109]],
  [0.42, [136, 34, 106]],
  [0.56, [186, 54, 85]],
  [0.70, [227, 89, 51]],
  [0.84, [249, 140, 10]],
  [0.94, [249, 201, 50]],
  [1.0, [252, 255, 164]],
];

function buildColorLUT(stops) {
  const lut = new Uint8ClampedArray(256 * 4);
  for (let i = 0; i < 256; i++) {
    const t = i / 255;
    let s0 = stops[0];
    let s1 = stops[stops.length - 1];
    for (let j = 0; j < stops.length - 1; j++) {
      if (t >= stops[j][0] && t <= stops[j + 1][0]) {
        s0 = stops[j];
        s1 = stops[j + 1];
        break;
      }
    }
    const span = s1[0] - s0[0] || 1;
    const f = (t - s0[0]) / span;
    const off = i * 4;
    lut[off] = Math.round(s0[1][0] + (s1[1][0] - s0[1][0]) * f);
    lut[off + 1] = Math.round(s0[1][1] + (s1[1][1] - s0[1][1]) * f);
    lut[off + 2] = Math.round(s0[1][2] + (s1[1][2] - s0[1][2]) * f);
    lut[off + 3] = 255;
  }
  return lut;
}

const PALETTES = {
  hqplayer: { lut: buildColorLUT(HQPLAYER_STOPS), bg: "rgb(0, 0, 0)" },
  inferno: { lut: buildColorLUT(INFERNO_STOPS), bg: "rgb(4, 3, 14)" },
};
const SCALE_CYCLE = ["auto", "log", "linear"];

function formatFreq(hz) {
  if (hz >= 1000) {
    const khz = hz / 1000;
    return Number.isInteger(khz) ? `${khz}k` : `${khz.toFixed(1)}k`;
  }
  return `${Math.round(hz)}`;
}

function formatSourceRate(bwHz) {
  if (!bwHz || bwHz <= 0) return "";
  const rateKhz = (bwHz * 2) / 1000;
  return Number.isInteger(rateKhz)
    ? `${rateKhz} kHz`
    : `${rateKhz.toFixed(1)} kHz`;
}

function formatDb(val) {
  if (val === null || val === undefined || val <= -120) return "-∞";
  return `${val.toFixed(1)}`;
}

class HQPlayerSpectrogramCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {
      title: "HQPlayer Spectrogram",
      palette: "hqplayer",
      scale: "auto",
      fps: 15,
      bins: 384,
      min_db: "auto",
      max_db: 0,
      height: 180,
      show_nyquist: true,
      show_levels: true,
    };
    this._hass = null;
    this._unsub = null;
    this._subSeq = 0;
    this._connected = false;
    this._idleTimer = null;
    this._retryTimer = null;
    this._resizeObserver = null;
    this._lastBw = 0;
    this._lastScale = "";
    this._lastMinFreq = 0;
    this._peakHold = [];
    this._peakHoldTs = [];
    this._columnImg = null;
    this._onVisibilityChange = this._handleVisibilityChange.bind(this);
  }

  static getStubConfig() {
    return {
      type: "custom:hqplayer-spectrogram-card",
      title: "HQPlayer Spectrogram",
      palette: "hqplayer",
      scale: "auto",
      min_db: "auto",
      show_nyquist: true,
      show_levels: true,
    };
  }

  setConfig(config) {
    if (!config) throw new Error("Invalid configuration");
    const minDb =
      config.min_db === undefined || config.min_db === "auto"
        ? "auto"
        : Number(config.min_db);
    this._config = {
      title: config.title ?? "HQPlayer Spectrogram",
      entry_id: config.entry_id || undefined,
      palette: PALETTES[config.palette] ? config.palette : "hqplayer",
      scale: SCALE_CYCLE.includes(config.scale) ? config.scale : "auto",
      fps: Math.min(30, Math.max(1, Number(config.fps ?? 15))),
      bins: Math.min(1025, Math.max(32, Number(config.bins ?? 384))),
      min_db: Number.isNaN(minDb) ? "auto" : minDb,
      max_db: Number(config.max_db ?? 0),
      height: Math.min(480, Math.max(80, Number(config.height ?? 180))),
      show_nyquist: config.show_nyquist !== false,
      show_levels: config.show_levels !== false,
    };
    this._columnImg = null;
    this._render();
    this._setupResizeObserver();
    this._resubscribe();
  }

  set hass(hass) {
    const firstSet = !this._hass && hass;
    this._hass = hass;
    if (firstSet && this.isConnected && !document.hidden) {
      this._subscribe();
    }
  }

  getCardSize() {
    return this._config.show_levels ? 5 : 4;
  }

  connectedCallback() {
    document.addEventListener("visibilitychange", this._onVisibilityChange);
    if (!this.shadowRoot.innerHTML) {
      this._render();
    }
    this._setupResizeObserver();
    if (this._hass && !document.hidden) {
      this._subscribe();
    }
  }

  disconnectedCallback() {
    document.removeEventListener("visibilitychange", this._onVisibilityChange);
    this._teardownResizeObserver();
    this._unsubscribe();
    this._clearIdleTimer();
  }

  _handleVisibilityChange() {
    if (document.hidden) {
      this._unsubscribe();
    } else if (this.isConnected && this._hass) {
      this._subscribe();
    }
  }

  _setupResizeObserver() {
    this._teardownResizeObserver();
    const row = this.shadowRoot.querySelector(".spec-row");
    if (!row || typeof ResizeObserver === "undefined") return;
    this._resizeObserver = new ResizeObserver(() => this._syncCanvasSize());
    this._resizeObserver.observe(row);
    this._syncCanvasSize();
  }

  _teardownResizeObserver() {
    if (this._resizeObserver) {
      this._resizeObserver.disconnect();
      this._resizeObserver = null;
    }
  }

  _syncPair(wrap, wf, ov, height, bg, anchorRight) {
    if (!wrap || !wf || !ov) return false;
    const width = Math.max(80, Math.floor(wrap.clientWidth));
    let resized = false;

    if (wf.width !== width || wf.height !== height) {
      let prev = null;
      if (wf.width > 0 && wf.height > 0) {
        prev = document.createElement("canvas");
        prev.width = wf.width;
        prev.height = wf.height;
        prev.getContext("2d").drawImage(wf, 0, 0);
      }
      wf.width = width;
      wf.height = height;
      const wfCtx = wf.getContext("2d");
      wfCtx.fillStyle = bg;
      wfCtx.fillRect(0, 0, width, height);
      if (prev) {
        wfCtx.drawImage(prev, anchorRight ? width - prev.width : 0, 0);
      }
    }

    if (ov.width !== width || ov.height !== height) {
      ov.width = width;
      ov.height = height;
      resized = true;
    }
    return resized;
  }

  _syncCanvasSize() {
    const height = this._config.height;
    const bg = (PALETTES[this._config.palette] || PALETTES.hqplayer).bg;
    const rL = this._syncPair(
      this.shadowRoot.querySelector(".wrap-l"),
      this.shadowRoot.querySelector(".waterfall-l"),
      this.shadowRoot.querySelector(".overlay-l"),
      height,
      bg,
      true
    );
    const rR = this._syncPair(
      this.shadowRoot.querySelector(".wrap-r"),
      this.shadowRoot.querySelector(".waterfall-r"),
      this.shadowRoot.querySelector(".overlay-r"),
      height,
      bg,
      false
    );
    if (rL || rR) {
      this._drawAxisOverlay();
    }
  }

  _resubscribe() {
    if (!this.isConnected || !this._hass || document.hidden) return;
    this._unsubscribe();
    this._subscribe();
  }

  _unsubscribe() {
    this._subSeq += 1;
    this._clearRetryTimer();
    if (this._unsub) {
      const fn = this._unsub;
      this._unsub = null;
      try {
        fn();
      } catch (_err) {
        // Ignore already-closed subscription
      }
    }
    this._connected = false;
  }

  _clearRetryTimer() {
    if (this._retryTimer) {
      clearTimeout(this._retryTimer);
      this._retryTimer = null;
    }
  }

  _scheduleRetry() {
    this._clearRetryTimer();
    if (!this.isConnected || document.hidden) return;
    this._retryTimer = setTimeout(() => {
      this._retryTimer = null;
      if (this.isConnected && !document.hidden && this._hass && !this._unsub) {
        this._subscribe();
      }
    }, 5000);
  }

  async _subscribe() {
    if (!this._hass || !this._hass.connection) return;
    this._clearRetryTimer();
    const seq = ++this._subSeq;
    const payload = {
      type: "hqplayer/subscribe_meter",
      bins: this._config.bins,
      scale: this._config.scale,
      fps: this._config.fps,
      min_db: this._config.min_db,
      max_db: this._config.max_db,
    };
    if (this._config.entry_id) {
      payload.entry_id = this._config.entry_id;
    }

    try {
      const unsub = await this._hass.connection.subscribeMessage(
        (msg) => this._onFrame(msg),
        payload
      );
      if (seq !== this._subSeq || !this.isConnected || document.hidden) {
        try {
          unsub();
        } catch (_err) {
          // Ignore
        }
        return;
      }
      this._unsub = unsub;
      this._connected = true;
    } catch (_err) {
      this._connected = false;
      this._setIdleState();
      if (seq === this._subSeq) {
        this._scheduleRetry();
      }
    }
  }

  _clearIdleTimer() {
    if (this._idleTimer) {
      clearTimeout(this._idleTimer);
      this._idleTimer = null;
    }
  }

  _resetIdleTimer() {
    this._clearIdleTimer();
    this._idleTimer = setTimeout(() => this._setIdleState(), 1500);
  }

  _setIdleState() {
    const badge = this.shadowRoot.querySelector(".source-badge");
    if (badge) {
      badge.textContent = "Idle";
      badge.classList.add("idle");
    }
    if (this._config.show_levels) {
      this._updateLevels([]);
    }
  }

  _cycleScale() {
    const idx = SCALE_CYCLE.indexOf(this._config.scale);
    const next = SCALE_CYCLE[(idx + 1) % SCALE_CYCLE.length];
    this._config.scale = next;
    this._updateScalePill();
    this._resubscribe();
  }

  _updateScalePill() {
    const pill = this.shadowRoot.querySelector(".scale-pill");
    if (!pill) return;
    const labelMap = { auto: "AUTO", log: "LOG", linear: "LIN" };
    const effective =
      this._config.scale === "auto" && this._lastScale
        ? `AUTO (${this._lastScale === "log" ? "LOG" : "LIN"})`
        : labelMap[this._config.scale] || "AUTO";
    pill.textContent = effective;
  }

  _onFrame(msg) {
    this._resetIdleTimer();

    // Update source badge
    const badge = this.shadowRoot.querySelector(".source-badge");
    if (badge) {
      const rateStr = formatSourceRate(msg.bw);
      const bitsStr =
        msg.bits < 0 ? "Float" : msg.bits > 0 ? `${msg.bits}-bit` : "";
      badge.textContent =
        rateStr && bitsStr ? `${rateStr} / ${bitsStr}` : rateStr || "Live";
      badge.classList.remove("idle");
    }

    const scaleChanged =
      this._lastBw !== msg.bw ||
      this._lastScale !== msg.scale ||
      this._lastMinFreq !== msg.min_freq;

    if (scaleChanged) {
      this._lastBw = msg.bw;
      this._lastScale = msg.scale;
      this._lastMinFreq = msg.min_freq ?? 0;
      this._updateScalePill();
      this._drawAxisOverlay();
    }

    // Decode Base64 uint8 bins (L and R)
    let rawL = "";
    let rawR = "";
    try {
      const srcL = typeof msg.bins_l === "string" ? msg.bins_l : msg.bins;
      const srcR = typeof msg.bins_r === "string" ? msg.bins_r : srcL;
      rawL = typeof srcL === "string" ? atob(srcL) : "";
      rawR = typeof srcR === "string" ? atob(srcR) : "";
    } catch (_err) {
      return;
    }
    const wfL = this.shadowRoot.querySelector(".waterfall-l");
    const wfR = this.shadowRoot.querySelector(".waterfall-r");
    if (wfL && rawL.length > 0) {
      this._drawWaterfallColumn(wfL, rawL, rawL.length, scaleChanged, "left");
    }
    if (wfR && rawR.length > 0) {
      this._drawWaterfallColumn(wfR, rawR, rawR.length, scaleChanged, "right");
    }

    if (this._config.show_levels && Array.isArray(msg.levels)) {
      this._updateLevels(msg.levels);
    }
  }

  _drawWaterfallColumn(wf, rawBins, numBins, markTransition, direction = "left") {
    const ctx = wf.getContext("2d");
    const w = wf.width;
    const h = wf.height;
    const colW = 2;

    if (w <= colW || h <= 0) return;

    if (direction === "right") {
      // Shift existing spectrogram right by colW; newest column at x = 0
      ctx.drawImage(wf, 0, 0, w - colW, h, colW, 0, w - colW, h);
    } else {
      // Shift existing spectrogram left by colW; newest column at x = w - colW
      ctx.drawImage(wf, colW, 0, w - colW, h, 0, 0, w - colW, h);
    }

    if (!this._columnImg || this._columnImg.height !== h) {
      this._columnImg = ctx.createImageData(colW, h);
    }
    const imgData = this._columnImg;
    const data = imgData.data;
    const lut = (PALETTES[this._config.palette] || PALETTES.hqplayer).lut;

    // y = 0 is top (highest frequency), y = h - 1 is bottom (lowest frequency)
    for (let y = 0; y < h; y++) {
      const normY = 1 - y / (h - 1 || 1);
      const binIdx = Math.min(
        numBins - 1,
        Math.max(0, Math.floor(normY * (numBins - 1)))
      );
      const q = rawBins.charCodeAt(binIdx);
      const lutOff = q * 4;
      const r = lut[lutOff];
      const g = lut[lutOff + 1];
      const b = lut[lutOff + 2];

      for (let x = 0; x < colW; x++) {
        const p = (y * colW + x) * 4;
        if (markTransition && x === 0 && y % 6 < 3) {
          data[p] = 255;
          data[p + 1] = 255;
          data[p + 2] = 255;
          data[p + 3] = 200;
        } else {
          data[p] = r;
          data[p + 1] = g;
          data[p + 2] = b;
          data[p + 3] = 255;
        }
      }
    }

    ctx.putImageData(imgData, direction === "right" ? 0 : w - colW, 0);
  }

  _drawAxisOverlay() {
    const overlays = [
      this.shadowRoot.querySelector(".overlay-l"),
      this.shadowRoot.querySelector(".overlay-r"),
    ].filter(Boolean);
    const yAxis = this.shadowRoot.querySelector(".y-axis");
    if (!overlays.length) return;

    for (const ov of overlays) {
      ov.getContext("2d").clearRect(0, 0, ov.width, ov.height);
    }
    if (yAxis) yAxis.innerHTML = "";

    const bw = this._lastBw;
    if (!bw || bw <= 0) return;

    const h = overlays[0].height;
    const scale = this._lastScale || "log";
    const minFreq = this._lastMinFreq || (scale === "log" ? 20 : 0);
    const toY = (freq) => {
      const normY =
        scale === "log"
          ? Math.log(freq / minFreq) / Math.log(bw / minFreq)
          : freq / bw;
      return Math.round((1 - normY) * (h - 1));
    };

    if (yAxis) {
      const maxEl = document.createElement("span");
      maxEl.className = "y-tick max";
      maxEl.textContent = `${formatFreq(bw)}Hz`;
      yAxis.appendChild(maxEl);
    }

    // Nyquist markers (base rate in red, 2x/4x sub-band in yellow)
    const nyquistYs = [];
    const sr = bw * 2;
    const is44 = Math.abs(sr / 44100 - Math.round(sr / 44100)) < 0.02;
    const baseNyq = is44 ? 22050 : 24000;
    if (this._config.show_nyquist && bw > baseNyq * 1.05) {
      const markers = [{ freq: baseNyq, cls: "nyquist-base", color: "rgba(255, 72, 72, 0.85)", dash: [4, 3] }];
      for (const mult of [2, 4]) {
        const f = baseNyq * mult;
        if (f < bw * 0.96) {
          markers.push({ freq: f, cls: "nyquist-sub", color: "rgba(255, 213, 79, 0.65)", dash: [4, 4] });
        }
      }
      for (const m of markers) {
        const y = toY(m.freq);
        if (y < 14 || y > h - 8) continue;
        nyquistYs.push(y);
        for (const ov of overlays) {
          const ctx = ov.getContext("2d");
          ctx.strokeStyle = m.color;
          ctx.lineWidth = 1;
          ctx.setLineDash(m.dash);
          ctx.beginPath();
          ctx.moveTo(0, y + 0.5);
          ctx.lineTo(ov.width, y + 0.5);
          ctx.stroke();
          ctx.setLineDash([]);
        }
        if (yAxis) {
          const tickEl = document.createElement("span");
          tickEl.className = `y-tick ${m.cls}`;
          tickEl.style.top = `${y}px`;
          tickEl.textContent = formatFreq(m.freq);
          yAxis.appendChild(tickEl);
        }
      }
    }

    let ticks = [];
    if (scale === "log") {
      const candidates = [
        20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 40000, 80000,
      ];
      ticks = candidates.filter((f) => f >= minFreq && f <= bw * 0.96);
    } else {
      const step =
        bw <= 25000
          ? 5000
          : bw <= 50000
          ? 10000
          : bw <= 100000
          ? 20000
          : 40000;
      for (let f = step; f <= bw * 0.96; f += step) {
        ticks.push(f);
      }
    }

    for (const freq of ticks) {
      const y = toY(freq);
      if (y < 18 || y > h - 8) continue;

      for (const ov of overlays) {
        const ctx = ov.getContext("2d");
        ctx.strokeStyle = "rgba(255, 255, 255, 0.12)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(0, y + 0.5);
        ctx.lineTo(ov.width, y + 0.5);
        ctx.stroke();
      }

      if (yAxis && !nyquistYs.some((ny) => Math.abs(ny - y) < 12)) {
        const tickEl = document.createElement("span");
        tickEl.className = "y-tick";
        tickEl.style.top = `${y}px`;
        tickEl.textContent = formatFreq(freq);
        yAxis.appendChild(tickEl);
      }
    }
  }

  _updateLevels(levels) {
    const container = this.shadowRoot.querySelector(".levels");
    if (!container) return;

    const minDb = -60;
    const maxDb = 0;
    const span = maxDb - minDb;
    const now = performance.now();

    const toPct = (db) => {
      if (db === null || db === undefined || db <= minDb) return 0;
      if (db >= maxDb) return 100;
      return ((db - minDb) / span) * 100;
    };

    const rows = container.querySelectorAll(".meter-row");
    const count = Math.max(rows.length, levels.length || 2);

    if (rows.length !== count) {
      container.innerHTML = "";
      for (let i = 0; i < count; i++) {
        const chName = i === 0 ? "L" : i === 1 ? "R" : `C${i + 1}`;
        const row = document.createElement("div");
        row.className = "meter-row";
        row.innerHTML = `
          <span class="ch-label">${chName}</span>
          <div class="bar-track">
            <div class="bar-peak"></div>
            <div class="bar-rms"></div>
            <div class="bar-hold"></div>
          </div>
          <span class="db-val">-∞</span>
        `;
        container.appendChild(row);
      }
    }

    const updatedRows = container.querySelectorAll(".meter-row");
    for (let i = 0; i < updatedRows.length; i++) {
      const row = updatedRows[i];
      const lv = levels[i];
      const rmsEl = row.querySelector(".bar-rms");
      const peakEl = row.querySelector(".bar-peak");
      const holdEl = row.querySelector(".bar-hold");
      const valEl = row.querySelector(".db-val");

      if (!lv) {
        rmsEl.style.width = "0%";
        peakEl.style.width = "0%";
        holdEl.style.opacity = "0";
        valEl.textContent = "-∞";
        this._peakHold[i] = minDb;
        continue;
      }

      const rmsPct = toPct(lv.r);
      const peakPct = toPct(lv.p);

      // Client-side decaying peak hold (1.2s hold, then decay)
      const prevHold = this._peakHold[i] ?? minDb;
      const prevTs = this._peakHoldTs[i] ?? now;
      let holdDb = prevHold;
      if (lv.p >= prevHold) {
        holdDb = lv.p;
        this._peakHoldTs[i] = now;
      } else if (now - prevTs > 1200) {
        holdDb = Math.max(lv.p, prevHold - 0.8);
      }
      this._peakHold[i] = holdDb;
      const holdPct = toPct(holdDb);

      rmsEl.style.width = `${rmsPct.toFixed(1)}%`;
      peakEl.style.width = `${peakPct.toFixed(1)}%`;
      if (holdPct > 0.5) {
        holdEl.style.opacity = "1";
        holdEl.style.left = `calc(${holdPct.toFixed(1)}% - 2px)`;
      } else {
        holdEl.style.opacity = "0";
      }
      valEl.textContent = formatDb(lv.p);
      valEl.classList.toggle("hot", lv.p > -1.0);
    }
  }

  _render() {
    const showLevels = this._config.show_levels;
    this.shadowRoot.innerHTML = `
      <style>
        :host {
          display: block;
        }
        ha-card {
          overflow: hidden;
          padding: 12px 14px;
        }
        .header {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 8px;
          margin-bottom: 10px;
        }
        .title {
          font-size: 14px;
          font-weight: 600;
          color: var(--primary-text-color);
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .badges {
          display: flex;
          align-items: center;
          gap: 6px;
          flex-shrink: 0;
        }
        .source-badge {
          font-size: 11px;
          font-weight: 500;
          padding: 2px 8px;
          border-radius: 10px;
          background: rgba(102, 187, 106, 0.18);
          color: #81c784;
          font-variant-numeric: tabular-nums;
        }
        .source-badge.idle {
          background: rgba(158, 158, 158, 0.18);
          color: var(--secondary-text-color);
        }
        .scale-pill {
          font-size: 11px;
          font-weight: 600;
          padding: 2px 8px;
          border-radius: 10px;
          border: 1px solid var(--divider-color, rgba(255, 255, 255, 0.16));
          background: transparent;
          color: var(--primary-text-color);
          cursor: pointer;
          user-select: none;
        }
        .scale-pill:hover {
          background: rgba(255, 255, 255, 0.08);
        }
        .spec-row {
          display: grid;
          grid-template-columns: 1fr 48px 1fr;
          gap: 4px;
          align-items: stretch;
        }
        .y-axis {
          position: relative;
          height: ${this._config.height}px;
          user-select: none;
        }
        .y-tick {
          position: absolute;
          left: 0;
          right: 0;
          text-align: center;
          font-size: 10px;
          line-height: 1;
          color: var(--secondary-text-color);
          font-variant-numeric: tabular-nums;
          white-space: nowrap;
          transform: translateY(-50%);
        }
        .y-tick.max {
          top: 2px;
          transform: none;
          font-weight: 600;
          color: var(--primary-text-color);
        }
        .y-tick.nyquist-base {
          color: #ff6b6b;
          font-weight: 700;
        }
        .y-tick.nyquist-sub {
          color: #ffd54f;
          font-weight: 600;
        }
        .canvas-wrap {
          position: relative;
          width: 100%;
          height: ${this._config.height}px;
          border-radius: 8px;
          overflow: hidden;
          background: ${(PALETTES[this._config.palette] || PALETTES.hqplayer).bg};
        }
        .ch-tag {
          position: absolute;
          top: 4px;
          font-size: 10px;
          font-weight: 700;
          color: rgba(255, 255, 255, 0.55);
          pointer-events: none;
          z-index: 2;
        }
        .ch-tag.left {
          left: 6px;
        }
        .ch-tag.right {
          right: 6px;
        }
        .canvas-wrap canvas {
          position: absolute;
          top: 0;
          left: 0;
          width: 100%;
          height: 100%;
          display: block;
        }
        .overlay {
          pointer-events: none;
        }
        .levels {
          margin-top: 10px;
          display: flex;
          flex-direction: column;
          gap: 5px;
        }
        .meter-row {
          display: grid;
          grid-template-columns: 18px 1fr 44px;
          align-items: center;
          gap: 8px;
        }
        .ch-label {
          font-size: 11px;
          font-weight: 600;
          color: var(--secondary-text-color);
          text-align: center;
        }
        .bar-track {
          position: relative;
          height: 10px;
          border-radius: 4px;
          background: rgba(255, 255, 255, 0.08);
          overflow: hidden;
        }
        .bar-peak,
        .bar-rms {
          position: absolute;
          top: 0;
          left: 0;
          height: 100%;
          border-radius: 4px;
          transition: width 50ms linear;
        }
        .bar-peak {
          background: linear-gradient(
            90deg,
            rgba(76, 175, 80, 0.45) 0%,
            rgba(255, 235, 59, 0.55) 75%,
            rgba(244, 67, 54, 0.65) 95%
          );
        }
        .bar-rms {
          background: linear-gradient(
            90deg,
            #4caf50 0%,
            #cddc39 70%,
            #ff9800 88%,
            #f44336 97%
          );
        }
        .bar-hold {
          position: absolute;
          top: 0;
          width: 2px;
          height: 100%;
          background: #ffffff;
          opacity: 0;
        }
        .db-val {
          font-size: 11px;
          font-variant-numeric: tabular-nums;
          text-align: right;
          color: var(--secondary-text-color);
        }
        .db-val.hot {
          color: #ff5252;
          font-weight: 700;
        }
        .meter-scale {
          display: grid;
          grid-template-columns: 18px 1fr 44px;
          gap: 8px;
          margin-top: 2px;
        }
        .meter-ticks {
          grid-column: 2;
          display: flex;
          justify-content: space-between;
          font-size: 9px;
          color: var(--secondary-text-color);
          opacity: 0.7;
        }
      </style>
      <ha-card>
        <div class="header">
          <div class="title">${this._escapeHtml(this._config.title)}</div>
          <div class="badges">
            <span class="source-badge idle">Idle</span>
            <button class="scale-pill" type="button" title="Toggle frequency scale">AUTO</button>
          </div>
        </div>
        <div class="spec-row">
          <div class="canvas-wrap wrap-l">
            <canvas class="waterfall-l"></canvas>
            <canvas class="overlay-l overlay"></canvas>
            <span class="ch-tag left">L</span>
          </div>
          <div class="y-axis"></div>
          <div class="canvas-wrap wrap-r">
            <canvas class="waterfall-r"></canvas>
            <canvas class="overlay-r overlay"></canvas>
            <span class="ch-tag right">R</span>
          </div>
        </div>
        ${
          showLevels
            ? `<div class="levels"></div>
               <div class="meter-scale">
                 <div class="meter-ticks">
                   <span>-60</span>
                   <span>-48</span>
                   <span>-36</span>
                   <span>-24</span>
                   <span>-12</span>
                   <span>-6</span>
                   <span>0 dB</span>
                 </div>
               </div>`
            : ""
        }
      </ha-card>
    `;

    const pill = this.shadowRoot.querySelector(".scale-pill");
    if (pill) {
      pill.addEventListener("click", () => this._cycleScale());
    }
    this._updateScalePill();
    this._syncCanvasSize();
    if (showLevels) {
      this._updateLevels([]);
    }
  }

  _escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }
}

if (!customElements.get("hqplayer-spectrogram-card")) {
  customElements.define("hqplayer-spectrogram-card", HQPlayerSpectrogramCard);
}

window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "hqplayer-spectrogram-card")) {
  window.customCards.push({
    type: "hqplayer-spectrogram-card",
    name: "HQPlayer Spectrogram Card",
    description: "Real-time spectrogram waterfall and L/R level meter from HQPlayer port 4322.",
  });
}
