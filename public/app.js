/* ==========================================================================
   BTC & XAUUSD Buy & Sell Entry Signal Dashboard — Interactive Terminal Controller
   ========================================================================== */

(() => {
  const state = {
    activeSymbol: localStorage.getItem("sig_symbol") || "BTCUSD",
    tf: localStorage.getItem("sig_tf") || "15m",
    mode: localStorage.getItem("sig_mode_v2") || "smc_fvg",
    direction: localStorage.getItem("sig_dir") || "both",
    chartEngine: localStorage.getItem("sig_chart_engine") || "tradingview",
    entryMode: "limit",
    simMode: localStorage.getItem("sig_sim_mode") || "compound",
    simFixedLotXau: parseFloat(localStorage.getItem("sig_sim_lot_xau") || "0.05") || 0.05,
    simFixedLotBtc: parseFloat(localStorage.getItem("sig_sim_lot_btc") || "0.05") || 0.05,
    simIncludeOpen: localStorage.getItem("sig_sim_open") !== "0",
    soundEnabled: localStorage.getItem("sig_sound") === "1",
    autoRefresh: true,
    refreshIntervalSec: 10,
    countdown: 10,
    layers: {
      smc: true,
      ema9: true,
      ema20: true,
      ema50: true,
      ema200: true,
      vwap: true,
      limitBox: true,
      levels: true,
      markers: true,
    },
    data: null,
    lastAlertKey: {},
    isFetching: false,
  };

  // Lightweight Charts handles
  let priceChart = null;
  let candleSeries = null;
  let zoneBoxPrimitive = null;
  let ema9Series = null;
  let ema20Series = null;
  let ema50Series = null;
  let ema200Series = null;
  let vwapSeries = null;
  let activePriceLines = [];
  let equityChart = null;
  let equitySeries = null;
  let equityBaselineLine = null;
  let equityPointMeta = new Map();
  let lastEquitySummaryHtml = { left: "Arahkan kursor ke kurva untuk detail per trade", right: "" };

  // Native Lightweight Charts v4 Series Primitive for Shaded Limit Zone & FVG Boxes
  class ZoneBoxPrimitive {
    constructor() {
      this._zones = [];
      this._chart = null;
      this._series = null;
      this._requestUpdate = null;
    }
    attached({ chart, series, requestUpdate }) {
      this._chart = chart;
      this._series = series;
      this._requestUpdate = requestUpdate;
    }
    detached() {
      this._chart = null;
      this._series = null;
      this._requestUpdate = null;
    }
    setZones(zones) {
      this._zones = zones || [];
      if (this._requestUpdate) this._requestUpdate();
    }
    updateAllViews() {}
    paneViews() {
      return [
        {
          zOrder: () => "bottom",
          renderer: () => ({
            draw: (target) => {
              if (!this._series || !this._chart || !this._zones.length) return;
              target.useMediaCoordinateSpace((scope) => {
                const ctx = scope.context;
                const width = scope.mediaSize.width;
                const height = scope.mediaSize.height;
                const timeScale = this._chart.timeScale();

                for (const z of this._zones) {
                  if (z.low == null || z.high == null) continue;
                  const yTop = this._series.priceToCoordinate(Math.max(z.low, z.high));
                  const yBot = this._series.priceToCoordinate(Math.min(z.low, z.high));
                  if (yTop === null || yBot === null) continue;

                  const top = Math.min(yTop, yBot);
                  const boxH = Math.max(Math.abs(yBot - yTop), 4);

                  let xStart = 0;
                  if (z.startTime != null) {
                    const xc = timeScale.timeToCoordinate(z.startTime);
                    if (xc !== null) {
                      xStart = Math.max(0, xc);
                    } else {
                      const vr = timeScale.getVisibleRange();
                      if (vr && z.startTime > vr.to) continue;
                      xStart = 0;
                    }
                  }
                  const boxW = width - xStart;
                  if (boxW <= 2) continue;

                  ctx.save();
                  ctx.fillStyle = z.fill;
                  ctx.fillRect(xStart, top, boxW, boxH);

                  // Crisp left accent bar + top & bottom borders
                  if (z.accentBar !== false) {
                    ctx.fillStyle = z.border;
                    ctx.fillRect(xStart, top, 3, boxH);
                  }

                  ctx.strokeStyle = z.border;
                  ctx.lineWidth = z.borderWidth || 1.25;
                  if (z.dashedBorder) ctx.setLineDash([4, 3]);
                  ctx.beginPath();
                  ctx.moveTo(xStart, top + 0.5);
                  ctx.lineTo(width, top + 0.5);
                  ctx.moveTo(xStart, top + boxH - 0.5);
                  ctx.lineTo(width, top + boxH - 0.5);
                  ctx.stroke();
                  ctx.setLineDash([]);

                  // Optional dashed 50% midpoint inside the box
                  if (z.showMid && boxH >= 14) {
                    const midY = Math.round(top + boxH / 2) + 0.5;
                    ctx.strokeStyle = z.midColor || z.border;
                    ctx.lineWidth = 1;
                    ctx.setLineDash([4, 4]);
                    ctx.beginPath();
                    ctx.moveTo(xStart + 4, midY);
                    ctx.lineTo(width, midY);
                    ctx.stroke();
                    ctx.setLineDash([]);
                  }

                  // Inline pill badge inside/above top-left of box
                  if (z.label) {
                    ctx.font = "700 10.5px JetBrains Mono, Consolas, monospace";
                    const padX = 6;
                    const textW = ctx.measureText(z.label).width;
                    const pillW = textW + padX * 2;
                    const pillH = 16;
                    const pillX = Math.min(Math.max(xStart + 8, 6), Math.max(6, width - pillW - 8));
                    const pillY = boxH >= 22 ? top + 4 : Math.max(4, top - pillH - 3);
                    if (pillY >= 0 && pillY + pillH <= height) {
                      ctx.fillStyle = z.pillBg || "rgba(7, 11, 18, 0.84)";
                      ctx.beginPath();
                      if (ctx.roundRect) {
                        ctx.roundRect(pillX, pillY, pillW, pillH, 4);
                      } else {
                        ctx.rect(pillX, pillY, pillW, pillH);
                      }
                      ctx.fill();
                      ctx.strokeStyle = z.border;
                      ctx.lineWidth = 1;
                      ctx.stroke();
                      ctx.fillStyle = z.textColor || "#e0f2fe";
                      ctx.textBaseline = "middle";
                      ctx.fillText(z.label, pillX + padX, pillY + pillH / 2 + 0.5);
                    }
                  }
                  ctx.restore();
                }
              });
            },
          }),
        },
      ];
    }
  }

  let rsiChart = null;
  let rsiSeries = null;
  let syncingRange = false;
  let lastTvKey = "";

  const $ = (id) => document.getElementById(id);

  function fmtPips(val, unit, withSign = true) {
    const n = Number(val || 0);
    const sgn = withSign ? (n > 0 ? "+" : n < 0 ? "-" : "") : "";
    const abs = Math.abs(n);
    if (unit === "USD") {
      const numStr = abs.toLocaleString("en-US", { minimumFractionDigits: 0, maximumFractionDigits: 1 });
      return `${sgn}$${numStr}`;
    }
    return `${sgn}${abs.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} pips`;
  }

  function tvIntervalFromTf(tf) {
    const map = { "1m": "1", "5m": "5", "15m": "15", "30m": "30", "1h": "60", "4h": "240", "1d": "D" };
    return map[tf] || "15";
  }

  function applyChartEngineVisibility() {
    const isTv = state.chartEngine === "tradingview";
    $("tv-chart-wrap").style.display = isTv ? "block" : "none";
    $("lw-chart-wrap").style.display = isTv ? "none" : "block";
    document.querySelectorAll("#chart-engine-group button").forEach((b) => {
      b.classList.toggle("active", b.dataset.engine === state.chartEngine);
    });
    if (!isTv && priceChart && rsiChart) {
      requestAnimationFrame(() => {
        const priceEl = $("price-chart");
        const rsiEl = $("rsi-chart");
        if (priceEl && priceEl.clientWidth > 0) {
          priceChart.applyOptions({ width: priceEl.clientWidth, height: 400 });
          rsiChart.applyOptions({ width: rsiEl.clientWidth, height: 115 });
          priceChart.timeScale().fitContent();
        }
      });
    }
  }

  function renderTradingViewWidget(asset) {
    const tvSym = (asset.symbol && asset.symbol.tv_symbol) || (state.activeSymbol === "XAUUSD" ? "ICMARKETS:XAUUSD" : "ICMARKETS:BTCUSD");
    const tvInt = tvIntervalFromTf(state.tf);
    const tp = asset.signal.trade_plan;
    const tpObj = tp.tp || tp.tp1;
    const isLocked = Boolean(asset.signal.locked_active);

    // Always update the live quick-levels strip above TradingView chart
    $("tv-symbol-pill").textContent = tvSym;
    $("tv-bar-zone").textContent = `$${fmtPrice(tp.limit_zone_low)} – $${fmtPrice(tp.limit_zone_high)}`;
    $("tv-bar-sl").textContent = `$${fmtPrice(tp.sl.price)} (${isLocked ? "LOCKED" : "FIXED"})`;
    $("tv-bar-tp").textContent = `$${fmtPrice(tpObj.price)}`;

    if (state.chartEngine !== "tradingview") return;

    const tvKey = `${tvSym}:${tvInt}`;
    if (lastTvKey === tvKey) return; // Don't reload iframe on 10s auto-refresh!
    lastTvKey = tvKey;

    const host = $("tv-widget-host");
    host.innerHTML = "";
    const wrap = document.createElement("div");
    wrap.className = "tradingview-widget-container";
    wrap.style.height = "100%";
    wrap.style.width = "100%";

    const inner = document.createElement("div");
    inner.className = "tradingview-widget-container__widget";
    inner.style.height = "100%";
    inner.style.width = "100%";
    wrap.appendChild(inner);

    const script = document.createElement("script");
    script.type = "text/javascript";
    script.src = "https://s3.tradingview.com/external-embedding/embed-widget-advanced-chart.js";
    script.async = true;
    script.textContent = JSON.stringify({
      autosize: true,
      symbol: tvSym,
      interval: tvInt,
      timezone: "Asia/Jakarta",
      theme: "dark",
      style: "1",
      locale: "id",
      backgroundColor: "#0b111d",
      gridColor: "rgba(148, 163, 184, 0.08)",
      allow_symbol_change: true,
      calendar: false,
      hide_side_toolbar: false,
      support_host: "https://www.tradingview.com",
    });
    wrap.appendChild(script);
    host.appendChild(wrap);
  }

  // ---------- Formatters ----------
  function fmtPrice(v, dec = 2) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
    return Number(v).toLocaleString("en-US", {
      minimumFractionDigits: dec,
      maximumFractionDigits: dec,
    });
  }

  function fmtWib(unixSec) {
    const d = new Date(unixSec * 1000);
    // Display in Asia/Jakarta (WIB, UTC+7)
    return new Intl.DateTimeFormat("id-ID", {
      timeZone: "Asia/Jakarta",
      day: "2-digit",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(d);
  }

  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(el._timer);
    el._timer = setTimeout(() => el.classList.remove("show"), 2600);
  }

  // ---------- Sound Chime (Web Audio API) ----------
  function playSignalChime(strong = false, dir = "BUY") {
    if (!state.soundEnabled) return;
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioCtx();
      const notes =
        dir === "SELL"
          ? strong
            ? [880, 659.25, 440]
            : [783.99, 523.25]
          : strong
          ? [587.33, 880, 1174.66]
          : [523.25, 783.99];
      notes.forEach((freq, i) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "triangle";
        osc.frequency.value = freq;
        const start = ctx.currentTime + i * 0.12;
        gain.gain.setValueAtTime(0.001, start);
        gain.gain.exponentialRampToValueAtTime(0.14, start + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.35);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(start);
        osc.stop(start + 0.38);
      });
    } catch (_) {
      // Ignore audio block errors before user gesture
    }
  }

  // ---------- Initialize Lightweight Charts ----------
  function initCharts() {
    const commonLayout = {
      background: { type: "solid", color: "#0b111d" },
      textColor: "#94a3b8",
      fontFamily: "JetBrains Mono, Consolas, monospace",
      fontSize: 11,
    };
    const commonGrid = {
      vertLines: { color: "rgba(148, 163, 184, 0.06)" },
      horzLines: { color: "rgba(148, 163, 184, 0.07)" },
    };

    const priceEl = $("price-chart");
    priceChart = LightweightCharts.createChart(priceEl, {
      layout: commonLayout,
      grid: commonGrid,
      crosshair: {
        mode: LightweightCharts.CrosshairMode.Normal,
        vertLine: { color: "rgba(148,163,184,0.35)", labelBackgroundColor: "#1e293b" },
        horzLine: { color: "rgba(148,163,184,0.35)", labelBackgroundColor: "#1e293b" },
      },
      rightPriceScale: {
        borderColor: "rgba(148, 163, 184, 0.14)",
        scaleMargins: { top: 0.12, bottom: 0.12 },
      },
      timeScale: {
        borderColor: "rgba(148, 163, 184, 0.14)",
        timeVisible: true,
        secondsVisible: false,
      },
      localization: {
        timeFormatter: (t) => fmtWib(t) + " WIB",
      },
    });

    candleSeries = priceChart.addCandlestickSeries({
      upColor: "#10b981",
      downColor: "#f43f5e",
      borderVisible: false,
      wickUpColor: "#10b981",
      wickDownColor: "#f43f5e",
    });

    if (typeof candleSeries.attachPrimitive === "function") {
      zoneBoxPrimitive = new ZoneBoxPrimitive();
      candleSeries.attachPrimitive(zoneBoxPrimitive);
    }

    ema9Series = priceChart.addLineSeries({
      color: "#2dd4bf",
      lineWidth: 1.3,
      priceLineVisible: false,
      lastValueVisible: false,
    });
    ema20Series = priceChart.addLineSeries({
      color: "#38bdf8",
      lineWidth: 1.5,
      priceLineVisible: false,
      lastValueVisible: false,
    });
    ema50Series = priceChart.addLineSeries({
      color: "#f59e0b",
      lineWidth: 1.5,
      priceLineVisible: false,
      lastValueVisible: false,
    });
    ema200Series = priceChart.addLineSeries({
      color: "#a78bfa",
      lineWidth: 1.8,
      priceLineVisible: false,
      lastValueVisible: false,
    });
    vwapSeries = priceChart.addLineSeries({
      color: "#f472b6",
      lineWidth: 1.2,
      lineStyle: LightweightCharts.LineStyle.Dashed,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    // RSI Sub-Chart
    const rsiEl = $("rsi-chart");
    rsiChart = LightweightCharts.createChart(rsiEl, {
      layout: commonLayout,
      grid: commonGrid,
      crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
      rightPriceScale: {
        borderColor: "rgba(148, 163, 184, 0.14)",
        scaleMargins: { top: 0.12, bottom: 0.12 },
      },
      timeScale: {
        borderColor: "rgba(148, 163, 184, 0.14)",
        timeVisible: true,
        secondsVisible: false,
      },
      localization: {
        timeFormatter: (t) => fmtWib(t) + " WIB",
      },
    });

    rsiSeries = rsiChart.addLineSeries({
      color: "#38bdf8",
      lineWidth: 1.8,
      priceLineVisible: false,
    });
    rsiSeries.createPriceLine({
      price: 70,
      color: "rgba(244, 63, 94, 0.45)",
      lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dashed,
      axisLabelVisible: true,
      title: "OB",
    });
    rsiSeries.createPriceLine({
      price: 50,
      color: "rgba(148, 163, 184, 0.28)",
      lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dotted,
      axisLabelVisible: false,
      title: "",
    });
    rsiSeries.createPriceLine({
      price: 30,
      color: "rgba(16, 185, 129, 0.48)",
      lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dashed,
      axisLabelVisible: true,
      title: "OS",
    });

    // Synchronize visible time range between price and RSI charts
    priceChart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (syncingRange || !range) return;
      syncingRange = true;
      rsiChart.timeScale().setVisibleLogicalRange(range);
      syncingRange = false;
    });
    rsiChart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (syncingRange || !range) return;
      syncingRange = true;
      priceChart.timeScale().setVisibleLogicalRange(range);
      syncingRange = false;
    });

    // Crosshair OHLC readout
    priceChart.subscribeCrosshairMove((param) => {
      if (!param || !param.time) {
        renderLatestOhlc();
        return;
      }
      const c = param.seriesData.get(candleSeries);
      if (c) {
        $("oh-o").textContent = fmtPrice(c.open);
        $("oh-h").textContent = fmtPrice(c.high);
        $("oh-l").textContent = fmtPrice(c.low);
        $("oh-c").textContent = fmtPrice(c.close);
        $("oh-c").style.color = c.close >= c.open ? "#34d399" : "#fb7185";
      }
      const e20 = param.seriesData.get(ema20Series);
      const e50 = param.seriesData.get(ema50Series);
      if (e20 && e20.value !== undefined) $("oh-e20").textContent = fmtPrice(e20.value);
      if (e50 && e50.value !== undefined) $("oh-e50").textContent = fmtPrice(e50.value);
    });

    // Responsive ResizeObserver (rAF-debounced to avoid ResizeObserver loop notice)
    let rafResize = 0;
    const ro = new ResizeObserver(() => {
      cancelAnimationFrame(rafResize);
      rafResize = requestAnimationFrame(() => {
        if (priceEl.clientWidth > 0) {
          priceChart.applyOptions({ width: priceEl.clientWidth, height: 400 });
          rsiChart.applyOptions({ width: rsiEl.clientWidth, height: 115 });
        }
      });
    });
    ro.observe(priceEl);

    // Equity Curve Simulator Chart (BaselineSeries: Emerald above start capital, Rose below)
    const equityEl = $("equity-chart");
    if (equityEl) {
      equityChart = LightweightCharts.createChart(equityEl, {
        layout: {
          background: { type: "solid", color: "#080d17" },
          textColor: "#94a3b8",
          fontFamily: "JetBrains Mono, Consolas, monospace",
          fontSize: 11,
        },
        grid: commonGrid,
        crosshair: {
          mode: LightweightCharts.CrosshairMode.Normal,
          vertLine: { color: "rgba(148,163,184,0.35)", labelBackgroundColor: "#1e293b" },
          horzLine: { color: "rgba(148,163,184,0.35)", labelBackgroundColor: "#1e293b" },
        },
        rightPriceScale: {
          borderColor: "rgba(148, 163, 184, 0.14)",
          scaleMargins: { top: 0.14, bottom: 0.14 },
        },
        timeScale: {
          borderColor: "rgba(148, 163, 184, 0.14)",
          timeVisible: true,
          secondsVisible: false,
          rightOffset: 2,
        },
        localization: {
          timeFormatter: (t) => fmtWib(t) + " WIB",
          priceFormatter: (p) => "$" + fmtPrice(p),
        },
      });

      equitySeries = equityChart.addBaselineSeries({
        baseValue: { type: "price", price: 1000 },
        topLineColor: "#10b981",
        topFillColor1: "rgba(16, 185, 129, 0.30)",
        topFillColor2: "rgba(16, 185, 129, 0.02)",
        bottomLineColor: "#f43f5e",
        bottomFillColor1: "rgba(244, 63, 94, 0.03)",
        bottomFillColor2: "rgba(244, 63, 94, 0.30)",
        lineWidth: 2,
        lastValueVisible: true,
        priceLineVisible: true,
      });

      equityChart.subscribeCrosshairMove((param) => {
        const titleEl = $("sim-hover-title");
        const metEl = $("sim-hover-metrics");
        if (!titleEl || !metEl) return;
        if (!param || !param.time || !equityPointMeta.has(param.time)) {
          titleEl.innerHTML = lastEquitySummaryHtml.left;
          metEl.innerHTML = lastEquitySummaryHtml.right;
          return;
        }
        const m = equityPointMeta.get(param.time);
        if (m.isStart) {
          titleEl.innerHTML = `<strong style="color:#e2e8f0">START • Modal Awal</strong>`;
          metEl.innerHTML = `Equity: <strong style="color:#38bdf8">$${fmtPrice(m.equityAfter)}</strong> • DD: 0.00%`;
        } else {
          const pnlCol = m.pnlUsd > 0 ? "#34d399" : m.pnlUsd < 0 ? "#fb7185" : "#94a3b8";
          const dirCol = m.dir === "SELL" ? "#fb7185" : "#34d399";
          const sign = m.pnlUsd >= 0 ? "+" : "-";
          const pctSign = m.pnlPct >= 0 ? "+" : "";
          titleEl.innerHTML = `<strong style="color:#e2e8f0">Trade #${m.idx}</strong> (${fmtWib(m.time)} WIB) • <span style="color:${dirCol};font-weight:700">${m.dir}</span> • ${m.outcome} • ${m.sizeText}`;
          metEl.innerHTML = `PnL: <strong style="color:${pnlCol}">${sign}$${fmtPrice(Math.abs(m.pnlUsd))} (${pctSign}${m.pnlPct.toFixed(2)}%)</strong> • Equity: <strong style="color:#e2e8f0">$${fmtPrice(m.equityAfter)}</strong> • DD: <strong style="color:#fb7185">-${m.ddPct.toFixed(2)}%</strong>`;
        }
      });

      let rafEqResize = 0;
      const roEq = new ResizeObserver(() => {
        cancelAnimationFrame(rafEqResize);
        rafEqResize = requestAnimationFrame(() => {
          if (equityEl.clientWidth > 0) {
            equityChart.applyOptions({ width: equityEl.clientWidth, height: 220 });
          }
        });
      });
      roEq.observe(equityEl);
    }
  }

  function renderLatestOhlc() {
    if (!state.data) return;
    const asset = state.data.assets[state.activeSymbol];
    if (!asset || !asset.chart || !asset.chart.candles.length) return;
    const last = asset.chart.candles[asset.chart.candles.length - 1];
    const ind = asset.signal.indicators;
    $("oh-o").textContent = fmtPrice(last.open);
    $("oh-h").textContent = fmtPrice(last.high);
    $("oh-l").textContent = fmtPrice(last.low);
    $("oh-c").textContent = fmtPrice(last.close);
    $("oh-c").style.color = last.close >= last.open ? "#34d399" : "#fb7185";
    $("oh-e20").textContent = fmtPrice(ind.ema20);
    $("oh-e50").textContent = fmtPrice(ind.ema50);
    $("oh-atr").textContent = fmtPrice(ind.atr14);
    $("oh-adx").textContent = ind.adx14 !== null ? ind.adx14.toFixed(1) : "--";
  }

  // ---------- Render Dual Hero Cards ----------
  function scoreColor(code, score) {
    if (code === "active_buy") return "#2dd4bf";
    if (code === "active_sell") return "#fb7185";
    if (code === "strong_buy") return "#10b981";
    if (code === "buy") return "#22c55e";
    if (code === "watch") return "#f59e0b";
    if (code === "strong_sell") return "#f43f5e";
    if (code === "sell") return "#fb7185";
    if (code === "watch_sell") return "#fb923c";
    return score >= 45 ? "#94a3b8" : "#64748b";
  }

  function wrColor(wr) {
    if (wr === null || wr === undefined) return "#94a3b8";
    if (wr >= 55) return "#34d399";
    if (wr >= 45) return "#fcd34d";
    return "#fb7185";
  }

  function fmtPf(pf) {
    if (pf === null || pf === undefined) return "--";
    return pf >= 99 ? "∞" : pf.toFixed(2);
  }

  function modeDisplayLabel(mode) {
    if (mode === "fibox_v2") return "FIBOX$SMC V2";
    if (mode === "smc_fvg") return "SMC / FVG";
    if (mode === "scalping") return "SCALPING";
    if (mode === "sniper_tight") return "SNIPER TIGHT SL";
    return (mode || "").toUpperCase();
  }

  function renderHeroCard(prefix, asset) {
    const tk = asset.ticker;
    const sig = asset.signal;
    const tp = sig.trade_plan;
    const st = asset.history.stats;
    const smc = sig.smc || {};

    $(`${prefix}-price`).textContent = "$" + fmtPrice(tk.last);
    const chgEl = $(`${prefix}-chg`);
    const sign = tk.change_pct >= 0 ? "+" : "";
    chgEl.textContent = `${sign}${tk.change_pct.toFixed(2)}%`;
    chgEl.className = `pct-pill mono ${tk.change_pct >= 0 ? "up" : "down"}`;

    if (prefix === "btc") {
      $("btc-hl").textContent = `24h H: $${fmtPrice(tk.high_24h)} • L: $${fmtPrice(tk.low_24h)}`;
    } else if (prefix === "xau") {
      const refEl = $("xau-spot-ref");
      if (asset.spot_ref) {
        refEl.style.display = "inline-flex";
        refEl.textContent = `Spot Ref (Swissquote): ${fmtPrice(asset.spot_ref.bid)} / ${fmtPrice(asset.spot_ref.ask)} • Spread ${asset.spot_ref.spread_pips} pips`;
      } else {
        refEl.style.display = "none";
      }
    }

    const vEl = $(`${prefix}-verdict`);
    vEl.textContent = sig.verdict;
    vEl.className = `verdict-badge ${sig.verdict_code}`;

    // Radial SVG gauge (circumference = 2 * pi * 30 = 188.5)
    const circ = 188.5;
    const pct = Math.max(0, Math.min(100, sig.score)) / 100;
    const gEl = $(`${prefix}-gauge`);
    gEl.style.strokeDashoffset = (circ * (1 - pct)).toFixed(2);
    gEl.setAttribute("stroke", scoreColor(sig.verdict_code, sig.score));
    $(`${prefix}-score`).textContent = sig.score;

    const isSell = sig.direction === "SELL";
    const tpObj = tp.tp || tp.tp1;
    $(`${prefix}-limit-lbl`).textContent = isSell ? "Sell Limit Zone" : "Buy Limit Zone";
    $(`${prefix}-limit`).textContent = `${fmtPrice(tp.limit_zone_low)}–${fmtPrice(tp.limit_zone_high)}`;
    $(`${prefix}-sl`).textContent = fmtPrice(tp.sl.price);
    $(`${prefix}-tp-lbl`).textContent = `Target TP (${tpObj.rr || "1:2"})`;
    $(`${prefix}-tp`).textContent = fmtPrice(tpObj.price);

    // Hero Win Rate & Total Trade Performance Strip
    const wrEl = $(`${prefix}-wr`);
    wrEl.textContent = st.win_rate_tp1 !== null ? `${st.win_rate_tp1.toFixed(1)}%` : "N/A";
    wrEl.style.color = wrColor(st.win_rate_tp1);
    $(`${prefix}-wl`).textContent = `${st.hit_tp1}W / ${st.stopped}L`;

    $(`${prefix}-trades`).textContent = `${st.total_trades}`;
    $(`${prefix}-open`).textContent = `${st.closed_trades} closed • ${st.open} open`;

    const netEl = $(`${prefix}-netr`);
    const pUnit = st.pip_unit || asset.symbol.pip_unit;
    const netPips = Number(st.net_pips ?? 0);
    const tpPips = Number(st.total_tp_pips ?? 0);
    const slPips = Number(st.total_sl_pips ?? 0);
    $(`${prefix}-pips-lbl`).textContent = pUnit === "pips" ? "Total TP / SL Pips" : "Total TP / SL USD";
    netEl.textContent = fmtPips(netPips, pUnit, true);
    netEl.style.color = netPips > 0 ? "#34d399" : netPips < 0 ? "#fb7185" : "#94a3b8";
    const tpStr = pUnit === "USD" ? `+$${Math.round(tpPips).toLocaleString("en-US")}` : `+${tpPips.toFixed(1)}`;
    const slStr = pUnit === "USD" ? `-$${Math.round(slPips).toLocaleString("en-US")}` : `-${slPips.toFixed(1)}`;
    $(`${prefix}-pf`).textContent = `TP ${tpStr} • SL ${slStr}`;

    // MTF Pills
    const mtfWrap = $(`${prefix}-mtf-pills`);
    mtfWrap.innerHTML = asset.mtf
      .map((m) => `<span class="mtf-dot-pill ${m.bias}" title="${m.label}: ${m.bias} (RSI ${m.rsi ?? '--'})">${m.label}</span>`)
      .join("");

    // SMC / FiboX$SMC V2 quick summary tag
    if (sig.fibox_v2) {
      const fv = sig.fibox_v2;
      $(`${prefix}-smc-tag`).textContent = `V2 ${sig.direction || "BUY"} • H1:${fv.h1_condition} • ${fv.model} • ${fv.gates_passed}/8`;
    } else {
      const fvgCnt = (smc.fvgs || []).length;
      const obCnt = (smc.obs || []).length;
      const zoneTxt = isSell
        ? smc.in_ote
          ? "Bear OTE"
          : smc.in_premium
          ? "Premium"
          : "Discount"
        : smc.in_ote
        ? "OTE"
        : smc.in_discount
        ? "Discount"
        : "Premium";
      $(`${prefix}-smc-tag`).textContent = `SMC ${sig.direction || "BUY"}: ${fvgCnt} FVG • ${obCnt} OB • ${zoneTxt}`;
    }
    const altTxt =
      state.direction === "both" && sig.alt_signal
        ? ` | Alt ${sig.alt_signal.direction}: ${sig.alt_signal.verdict} (${sig.alt_signal.score})`
        : "";
    $(`${prefix}-hint`).textContent = `${sig.verdict_hint}${altTxt}`;
  }

  // ---------- Render Active Chart & Layers ----------
  function renderChart(asset) {
    if (!asset.chart) return;
    const ch = asset.chart;
    const tp = asset.signal.trade_plan;
    const ind = asset.signal.indicators;
    const smc = asset.signal.smc || {};
    const isSell = asset.signal.direction === "SELL";

    const tvSym = (asset.symbol && asset.symbol.tv_symbol) || asset.symbol.short;
    $("chart-title").textContent = `${tvSym} • ${asset.tf_label} Live Chart`;
    const dirBadge = state.direction === "both" ? "BUY+SELL" : state.direction.toUpperCase();
    $("chart-mode-chip").textContent = `${modeDisplayLabel(state.mode)} • ${dirBadge}`;
    renderTradingViewWidget(asset);

    candleSeries.setData(ch.candles);
    ema9Series.setData(state.layers.ema9 && ch.ema9 ? ch.ema9 : []);
    ema20Series.setData(state.layers.ema20 ? ch.ema20 : []);
    ema50Series.setData(state.layers.ema50 ? ch.ema50 : []);
    ema200Series.setData(state.layers.ema200 ? ch.ema200 : []);
    vwapSeries.setData(state.layers.vwap ? ch.vwap : []);

    // Historical BUY & SELL Entry Markers
    if (state.layers.markers && asset.history.chart_markers.length) {
      const markers = asset.history.chart_markers.map((m) => {
        const mSell = m.direction === "SELL" || m.verdict_code === "sell" || m.verdict_code === "strong_sell";
        if (mSell) {
          const lbl = m.model
            ? `${m.model === "CONTINUATION" ? "C" : "R"}-SELL`
            : m.verdict_code === "strong_sell"
            ? "S-SELL"
            : "SELL";
          return {
            time: m.time,
            position: "aboveBar",
            color: m.verdict_code === "strong_sell" ? "#f43f5e" : "#fb7185",
            shape: "arrowDown",
            text: `${lbl} (${m.score})`,
          };
        }
        const lbl = m.model
          ? `${m.model === "CONTINUATION" ? "C" : "R"}-BUY`
          : m.verdict_code === "strong_buy"
          ? "S-BUY"
          : "BUY";
        return {
          time: m.time,
          position: "belowBar",
          color: m.verdict_code === "strong_buy" ? "#10b981" : "#34d399",
          shape: "arrowUp",
          text: `${lbl} (${m.score})`,
        };
      });
      candleSeries.setMarkers(markers);
    } else {
      candleSeries.setMarkers([]);
    }

    // Clear old horizontal price lines
    activePriceLines.forEach((pl) => {
      try { candleSeries.removePriceLine(pl); } catch (_) {}
    });
    activePriceLines = [];

    // SMC / FVG Overlays (Bullish or Bearish FVG, Order Block, Fibo V2 / Equilibrium 50%)
    if (state.layers.smc && smc) {
      if (smc.fvgs && smc.fvgs.length > 0) {
        const f = smc.fvgs[0];
        const fvgCol = isSell ? "#fb7185" : "#c084fc";
        const fvgColSoft = isSell ? "rgba(251, 113, 133, 0.8)" : "rgba(192, 132, 252, 0.8)";
        const fvgPrefix = isSell ? "BEAR FVG" : "FVG";
        activePriceLines.push(
          candleSeries.createPriceLine({
            price: f.top,
            color: fvgCol,
            lineWidth: 1.5,
            lineStyle: LightweightCharts.LineStyle.Solid,
            axisLabelVisible: true,
            title: f.tapped_now ? `${fvgPrefix} TOP (TAP)` : `${fvgPrefix} TOP`,
          })
        );
        activePriceLines.push(
          candleSeries.createPriceLine({
            price: f.bottom,
            color: fvgColSoft,
            lineWidth: 1.5,
            lineStyle: LightweightCharts.LineStyle.Dashed,
            axisLabelVisible: true,
            title: `${fvgPrefix} BOT`,
          })
        );
      }
      if (smc.obs && smc.obs.length > 0) {
        const ob = smc.obs[0];
        activePriceLines.push(
          candleSeries.createPriceLine({
            price: isSell ? ob.low : ob.high,
            color: isSell ? "rgba(249, 115, 22, 0.78)" : "rgba(56, 189, 248, 0.7)",
            lineWidth: 1,
            lineStyle: LightweightCharts.LineStyle.Dotted,
            axisLabelVisible: true,
            title: isSell
              ? ob.tapped_now
                ? "BEAR OB (TAP)"
                : "BEAR OB"
              : ob.tapped_now
              ? "BULL OB (TAP)"
              : "BULL OB",
          })
        );
      }
      if (asset.signal.fibox_v2 && asset.signal.fibox_v2.fibo) {
        // Plot all 4 Fibonacci V2 H1 Retracement Levels + BOS H1 directly on chart!
        const fb = asset.signal.fibox_v2.fibo;
        const fibDefs = [
          { price: fb.r382, color: "rgba(250, 204, 21, 0.55)", title: "FIBO R0.382" },
          { price: fb.r500, color: "rgba(251, 146, 60, 0.65)", title: "FIBO R0.500" },
          { price: fb.r618, color: isSell ? "rgba(244, 63, 94, 0.74)" : "rgba(16, 185, 129, 0.72)", title: "FIBO R0.618" },
          { price: fb.r786, color: "rgba(192, 132, 252, 0.70)", title: "FIBO R0.786" },
        ];
        fibDefs.forEach((fd) => {
          activePriceLines.push(
            candleSeries.createPriceLine({
              price: fd.price,
              color: fd.color,
              lineWidth: 1,
              lineStyle: LightweightCharts.LineStyle.Dashed,
              axisLabelVisible: true,
              title: fd.title,
            })
          );
        });
        if (asset.signal.fibox_v2.bos_h1_level) {
          activePriceLines.push(
            candleSeries.createPriceLine({
              price: asset.signal.fibox_v2.bos_h1_level,
              color: isSell ? "#fb7185" : "#eab308",
              lineWidth: 1.5,
              lineStyle: LightweightCharts.LineStyle.Solid,
              axisLabelVisible: true,
              title: isSell ? "BEAR BOS H1" : "BULL BOS H1",
            })
          );
        }
      } else if (smc.equilibrium) {
        activePriceLines.push(
          candleSeries.createPriceLine({
            price: smc.equilibrium,
            color: "rgba(148, 163, 184, 0.45)",
            lineWidth: 1,
            lineStyle: LightweightCharts.LineStyle.LargeDashed,
            axisLabelVisible: true,
            title: "EQ 50%",
          })
        );
      }
    }

    // Build shaded zone boxes (Active FVG + Limit Zone Cicil Box)
    if (zoneBoxPrimitive) {
      const candlesArr = ch.candles || [];
      const snapTime = (ts, fallbackBars = 42) => {
        if (!candlesArr.length) return null;
        if (ts == null) {
          return candlesArr[Math.max(0, candlesArr.length - fallbackBars)].time;
        }
        if (ts <= candlesArr[0].time) return candlesArr[0].time;
        for (let k = 0; k < candlesArr.length; k++) {
          if (candlesArr[k].time >= ts) return candlesArr[k].time;
        }
        return candlesArr[Math.max(0, candlesArr.length - fallbackBars)].time;
      };

      const zones = [];
      if (state.layers.smc && smc && smc.fvgs && smc.fvgs.length > 0) {
        const f = smc.fvgs[0];
        zones.push({
          low: f.bottom,
          high: f.top,
          startTime: snapTime(f.time, 50),
          fill: isSell ? "rgba(244, 63, 94, 0.08)" : "rgba(192, 132, 252, 0.09)",
          border: isSell ? "rgba(251, 113, 133, 0.45)" : "rgba(192, 132, 252, 0.45)",
          borderWidth: 1,
          dashedBorder: true,
          accentBar: false,
          showMid: false,
          label: null,
        });
      }
      if (state.layers.limitBox && tp && tp.limit_zone_low != null && tp.limit_zone_high != null) {
        const isLocked = Boolean(asset.signal.locked_active);
        const lzTitle = isLocked
          ? `🔒 LOCKED ${isSell ? "SELL" : "BUY"} ZONE  $${fmtPrice(tp.limit_zone_low)} – $${fmtPrice(tp.limit_zone_high)}`
          : `${isSell ? "SELL" : "BUY"} LIMIT ZONE (CICIL)  $${fmtPrice(tp.limit_zone_low)} – $${fmtPrice(tp.limit_zone_high)}`;
        zones.push({
          low: tp.limit_zone_low,
          high: tp.limit_zone_high,
          startTime: snapTime(tp.limit_zone_start, 45),
          fill: isSell ? "rgba(251, 113, 133, 0.16)" : "rgba(56, 189, 248, 0.16)",
          border: isSell ? "rgba(251, 113, 133, 0.88)" : "rgba(56, 189, 248, 0.88)",
          midColor: isSell ? "rgba(251, 113, 133, 0.42)" : "rgba(56, 189, 248, 0.42)",
          pillBg: isSell ? "rgba(38, 12, 22, 0.88)" : "rgba(9, 24, 40, 0.88)",
          textColor: isSell ? "#fecdd3" : "#bae6fd",
          borderWidth: 1.4,
          showMid: true,
          label: lzTitle,
        });
      }
      zoneBoxPrimitive.setZones(zones);
    }

    if (state.layers.levels) {
      const isLocked = Boolean(asset.signal.locked_active);
      const tpObj = tp.tp || tp.tp1;
      const defs = [
        { price: tpObj.price, color: "#10b981", style: 2, title: isLocked ? `TP (${tpObj.rr || "1:2"} LOCKED)` : `TP (${tpObj.rr || "1:2"} FIXED)` },
        {
          price: tp.limit_zone_high,
          color: isSell ? "rgba(251, 113, 133, 0.72)" : "rgba(56, 189, 248, 0.72)",
          style: 3,
          title: isSell ? "SELL ZONE TOP" : "BUY ZONE TOP",
        },
        {
          price: tp.limit_zone_low,
          color: isSell ? "rgba(251, 113, 133, 0.72)" : "rgba(56, 189, 248, 0.72)",
          style: 3,
          title: isSell ? "SELL ZONE BOT" : "BUY ZONE BOT",
        },
        { price: tp.sl.price, color: "#f43f5e", style: 2, title: isLocked ? "SL (LOCKED)" : "SL (FIXED)" },
      ];
      if (isLocked) {
        defs.push({
          price: tp.entry_ref || tp.limit_entry_mid,
          color: "#fbbf24",
          style: 0,
          title: `LIMIT ENTRY (${asset.signal.direction})`,
        });
      }
      defs.forEach((d) => {
        activePriceLines.push(
          candleSeries.createPriceLine({
            price: d.price,
            color: d.color,
            lineWidth: 1.5,
            lineStyle: d.style,
            axisLabelVisible: true,
            title: d.title,
          })
        );
      });
    }

    // RSI sub-chart
    rsiSeries.setData(ch.rsi14);
    $("sub-rsi").textContent = ind.rsi14 !== null ? ind.rsi14.toFixed(1) : "--";
    $("sub-stoch").textContent =
      ind.stoch_k !== null && ind.stoch_d !== null
        ? `${ind.stoch_k.toFixed(0)} / ${ind.stoch_d.toFixed(0)}`
        : "--";
    const mh = ind.macd_hist;
    const mhEl = $("sub-macd");
    mhEl.textContent = mh !== null ? (mh >= 0 ? "+" : "") + mh.toFixed(3) : "--";
    mhEl.style.color = mh >= 0 ? "#34d399" : "#fb7185";
    const divTxt = ind.bull_div ? " • ★ Bullish Div!" : ind.bear_div ? " • ★ Bearish Div!" : "";
    $("sub-pattern").textContent = `Candle: ${ind.pattern}${divTxt}`;

    renderLatestOhlc();
  }

  // ---------- Render Right Column (Setup, Checklist, MTF, Calc) ----------
  function renderDetails(asset) {
    const sig = asset.signal;
    const tp = sig.trade_plan;
    const unit = asset.symbol.pip_unit;
    const dir = sig.direction || "BUY";
    const isSell = dir === "SELL";

    $("setup-panel-title").textContent = `Rencana ${dir} Entry • ${asset.symbol.short} (${asset.tf_label})`;
    $("tp-limit-lbl").textContent = isSell ? "Sell Limit Zone" : "Buy Limit Zone";

    const banner = $("detail-verdict-banner");
    banner.className = `verdict-banner ${sig.verdict_code}`;
    $("detail-verdict-text").textContent = sig.verdict;
    $("detail-verdict-text").style.color = scoreColor(sig.verdict_code, sig.score);
    $("detail-score-text").textContent = `${sig.score}/100`;
    $("detail-hint").textContent = sig.verdict_hint;

    // SMC / FVG Live Chips
    const smc = sig.smc || {};
    const fvgLen = (smc.fvgs || []).length;
    const obLen = (smc.obs || []).length;
    const chips = isSell
      ? [
          `<span class="smc-chip ${smc.bos_bear ? "sell-on" : ""}">${smc.bos_bear ? "✓ BOS Bearish" : "○ No BOS"}</span>`,
          `<span class="smc-chip ${smc.fvg_tapped ? "fvg" : fvgLen ? "warn" : ""}">${smc.fvg_tapped ? "★ Bear FVG Tapped" : fvgLen ? `◆ ${fvgLen} Bear FVG` : "○ 0 FVG"}</span>`,
          `<span class="smc-chip ${smc.ob_tapped ? "sell-on" : obLen ? "warn" : ""}">${smc.ob_tapped ? "★ Bear OB Tapped" : obLen ? `■ ${obLen} Bear OB` : "○ 0 OB"}</span>`,
          `<span class="smc-chip ${smc.bsl_sweep ? "sell-on" : ""}">${smc.bsl_sweep ? "⚡ BSL Sweep" : "○ No Sweep"}</span>`,
          `<span class="smc-chip ${smc.in_ote || smc.in_premium ? "sell-on" : "warn"}">${smc.in_ote ? "Bear OTE" : smc.in_premium ? "Premium" : "Discount"} (${smc.pos_pct ?? "--"}%)</span>`,
        ]
      : [
          `<span class="smc-chip ${smc.bos_bull ? "on" : ""}">${smc.bos_bull ? "✓ BOS Bullish" : "○ No BOS"}</span>`,
          `<span class="smc-chip ${smc.fvg_tapped ? "fvg" : fvgLen ? "warn" : ""}">${smc.fvg_tapped ? "★ FVG Tapped" : fvgLen ? `◆ ${fvgLen} FVG Aktif` : "○ 0 FVG"}</span>`,
          `<span class="smc-chip ${smc.ob_tapped ? "on" : obLen ? "warn" : ""}">${smc.ob_tapped ? "★ OB Tapped" : obLen ? `■ ${obLen} Bull OB` : "○ 0 OB"}</span>`,
          `<span class="smc-chip ${smc.ssl_sweep ? "on" : ""}">${smc.ssl_sweep ? "⚡ SSL Sweep" : "○ No Sweep"}</span>`,
          `<span class="smc-chip ${smc.in_ote || smc.in_discount ? "on" : "warn"}">${smc.in_ote ? "OTE" : smc.in_discount ? "Discount" : "Premium"} (${smc.pos_pct ?? "--"}%)</span>`,
        ];
    $("smc-chips-row").innerHTML = chips.join("");

    // FiboX$SMC V2 dedicated card
    const fiboxCard = $("fibox-card");
    if (sig.fibox_v2) {
      const fv = sig.fibox_v2;
      const fb = fv.fibo;
      fiboxCard.classList.add("show");
      fiboxCard.classList.toggle("sell", isSell);
      $("fibox-model-badge").textContent = `FO PHYSICS V2 (${dir}) • H1 ${fv.h1_condition} • MODEL: ${fv.model}`;
      $("fibox-gates-badge").textContent = `${fv.gates_passed}/${fv.gates_total} LULUS`;
      $("fibox-gates-badge").style.color = fv.gates_passed === 8 ? (isSell ? "#fb7185" : "#34d399") : "#fcd34d";
      $("fb-382").textContent = fmtPrice(fb.r382);
      $("fb-500").textContent = fmtPrice(fb.r500);
      $("fb-618").textContent = fmtPrice(fb.r618);
      $("fb-786").textContent = fmtPrice(fb.r786);
      $("fibox-anchor").textContent = isSell
        ? `H1 Impuls LH→LL: ${fmtPrice(fb.hl)} → ${fmtPrice(fb.hh)} (Depth ${fb.depth_pct}%)`
        : `H1 Impuls HL→HH: ${fmtPrice(fb.hl)} → ${fmtPrice(fb.hh)} (Depth ${fb.depth_pct}%)`;
      $("fibox-fbr").textContent = `False BO H1: ${fv.false_breakout_rate !== null ? fv.false_breakout_rate + "%" : "N/A"}`;
    } else {
      fiboxCard.classList.remove("show");
      fiboxCard.classList.remove("sell");
    }

    const isLocked = Boolean(sig.locked_active && sig.active_trade);
    const entryLbl = $("tp-entry-lbl");
    const entryTag = $("tp-entry-tag");
    if (isLocked) {
      const at = sig.active_trade;
      const fltP = at.floating_pips ?? 0;
      entryLbl.textContent = `Entry Limit Tertrigger (${at.time_wib})`;
      entryTag.textContent = `🔒 ${fmtPips(fltP, unit, true)}`;
      entryTag.style.color = fltP >= 0 ? "#34d399" : "#fb7185";
      $("tp-market").textContent = "$" + fmtPrice(tp.entry_ref || tp.limit_entry_mid);
      $("tp-live-ref").textContent = `Harga Live: $${fmtPrice(at.live_price)}`;
    } else {
      entryLbl.textContent = isSell ? "Sell Limit Entry" : "Buy Limit Entry";
      entryTag.textContent = "LIMIT ORDER";
      entryTag.style.color = "#38bdf8";
      $("tp-market").textContent = "$" + fmtPrice(tp.limit_entry_mid);
      $("tp-live-ref").textContent = `Harga Live: $${fmtPrice(tp.entry_market)}`;
    }

    $("tp-sup-res").textContent = isSell
      ? `Supply/POI: $${fmtPrice(tp.nearest_resistance)} • SSL/Target: $${fmtPrice(tp.nearest_support)}`
      : `Demand/POI: $${fmtPrice(tp.nearest_support)} • BSL/Res: $${fmtPrice(tp.nearest_resistance)}`;
    $("tp-limit-zone").textContent = `$${fmtPrice(tp.limit_zone_low)} – $${fmtPrice(tp.limit_zone_high)}`;

    $("tp-sl").textContent = "$" + fmtPrice(tp.sl.price);
    const slBadge = $("tp-sl-badge");
    const slStyle = tp.sl_style || "STRUCTURAL SL";
    const slAtr = tp.sl_atr_mult ? ` • ${tp.sl_atr_mult}x ATR` : "";
    slBadge.textContent = `${slStyle}${slAtr} • ${isLocked ? "LOCKED" : "FIXED"}`;
    slBadge.className = `sl-style-badge mono ${slStyle.includes("TIGHT") ? "tight" : slStyle.includes("SCALP") ? "scalp" : ""}`;
    const slSign = isSell ? "+" : "-";
    const tpSign = isSell ? "-" : "+";
    $("tp-sl-dist").textContent = `${slSign}${tp.sl.pips} ${unit} (${slSign}${tp.sl.pct}%)`;
    $("tp-res-rr").textContent = isSell
      ? `Ruang ke SSL/Support terdekat: ${tp.risk_to_resistance_rr}R • ATR(14): $${fmtPrice(tp.atr)}`
      : `Ruang ke BSL/Res terdekat: ${tp.risk_to_resistance_rr}R • ATR(14): $${fmtPrice(tp.atr)}`;

    const tpObj = tp.tp || tp.tp1;
    $("tp-rr").textContent = `${tpObj.rr || "1:2"} • 100%`;
    $("tp-price").textContent = "$" + fmtPrice(tpObj.price);
    $("tp-dist").textContent = `${tpSign}${tpObj.pips} ${unit} (${tpSign}${tpObj.pct}%)`;
    const refNote = $("tp-ref-note");
    const refVal = $("tp-ref-val");
    if (isLocked) {
      refNote.classList.add("hit");
      $("tp-ref-label").textContent = "🔒 Limit Entry & SL Terkunci:";
      refVal.textContent = `Limit $${fmtPrice(tp.entry_ref || tp.limit_entry_mid)} (1:2 Tetap)`;
    } else {
      refNote.classList.remove("hit");
      $("tp-ref-label").textContent = "🎯 Acuan Target 1:2:";
      refVal.textContent = `Limit Zone Mid $${fmtPrice(tp.entry_ref || tp.limit_entry_mid)} (Tetap)`;
    }

    // 7-Pillar / 8-Gate Checklist
    const isV2 = Boolean(sig.fibox_v2);
    const passCount = sig.checklist.filter((c) => c.status === "pass").length;
    $("checklist-panel-title").textContent = isV2
      ? `Checklist 8 Gerbang Wajib (FiboX$SMC V2 • ${dir})`
      : `Checklist Konfluensi ${dir} (7 Pilar)`;
    $("checklist-pass-count").textContent = isV2
      ? `${passCount}/${sig.checklist.length} LULUS`
      : `${passCount}/${sig.checklist.length} PASS`;
    $("checklist-container").innerHTML = sig.checklist
      .map((item) => {
        const w = Math.round((item.score / item.max) * 100);
        const rightLbl = isV2
          ? `<span style="color:${item.status === "pass" ? "#34d399" : "#fb7185"}; font-weight:700;">${item.status === "pass" ? "LULUS" : "GAGAL"}</span>`
          : `${item.score}/${item.max}`;
        return `
          <div class="check-item">
            <div class="check-top">
              <span class="check-left">
                <span class="status-dot ${item.status}"></span>
                <span>${item.title}</span>
              </span>
              <span class="mono" style="color:var(--text-secondary)">${rightLbl}</span>
            </div>
            <div class="check-detail">${item.detail}</div>
            <div class="mini-bar-track">
              <div class="mini-bar-fill ${item.status}" style="width:${w}%"></div>
            </div>
          </div>
        `;
      })
      .join("");

    // MTF Alignment Table
    $("mtf-tbody").innerHTML = asset.mtf
      .map((m) => {
        const activeRow = m.tf === state.tf ? 'style="background:rgba(56,189,248,0.08)"' : "";
        const aboveTxt = m.above_ema50 === null ? "--" : m.above_ema50 ? "Above ↑" : "Below ↓";
        const aboveCol = m.above_ema50 ? "#34d399" : "#fb7185";
        return `
          <tr ${activeRow}>
            <td class="mono" style="font-weight:700;">${m.label}</td>
            <td><span class="mtf-dot-pill ${m.bias}">${m.bias}</span></td>
            <td style="color:var(--text-secondary); font-size:11.5px;">${m.ema_stack}</td>
            <td class="mono">${m.rsi !== null ? m.rsi.toFixed(1) : "--"}</td>
            <td class="mono" style="color:${aboveCol}; font-weight:600;">${aboveTxt}</td>
          </tr>
        `;
      })
      .join("");

    // Historical Table
    renderHistory(asset);

    // Risk & Lot Calculator
    updateCalculator();
  }

  // ---------- Interactive Capital & Equity Curve Simulator ----------
  function syncSimModeUi() {
    const isLot = state.simMode === "fixed_lot";
    const isXau = state.activeSymbol === "XAUUSD";
    const riskGroup = $("sim-risk-group");
    const lotGroup = $("sim-lot-group");
    if (riskGroup) riskGroup.style.display = isLot ? "none" : "flex";
    if (lotGroup) lotGroup.style.display = isLot ? "flex" : "none";

    document.querySelectorAll("#sim-mode-group button").forEach((b) => {
      b.classList.toggle("active", b.dataset.simmode === state.simMode);
    });

    const lotInput = $("sim-fixed-lot");
    const lotLbl = $("sim-lot-label");
    if (lotLbl) {
      lotLbl.textContent = isXau ? "Lot Tetap XAUUSD (1 lot = 100 oz)" : "Ukuran Tetap BTC (satuan BTC)";
    }
    if (lotInput) {
      const savedLot = isXau ? state.simFixedLotXau : state.simFixedLotBtc;
      if (parseFloat(lotInput.value) !== savedLot) {
        lotInput.value = String(savedLot);
      }
      document.querySelectorAll("#sim-lot-presets .sim-pill").forEach((p) => {
        p.classList.toggle("active", Math.abs(parseFloat(p.dataset.simlot) - savedLot) < 1e-6);
      });
    }

    const capVal = parseFloat($("sim-capital")?.value || "1000") || 1000;
    document.querySelectorAll("#sim-cap-presets .sim-pill").forEach((p) => {
      p.classList.toggle("active", Math.abs(parseFloat(p.dataset.cap) - capVal) < 1e-6);
    });

    const riskVal = parseFloat($("sim-risk-pct")?.value || "1") || 1;
    document.querySelectorAll("#sim-risk-presets .sim-pill").forEach((p) => {
      p.classList.toggle("active", Math.abs(parseFloat(p.dataset.simrisk) - riskVal) < 1e-6);
    });

    const badge = $("sim-mode-badge");
    if (badge) {
      if (state.simMode === "compound") {
        badge.textContent = `COMPOUND ${riskVal.toFixed(riskVal % 1 === 0 ? 1 : 2)}%`;
      } else if (state.simMode === "fixed_risk") {
        badge.textContent = `FLAT RISK ${riskVal.toFixed(riskVal % 1 === 0 ? 1 : 2)}% ($${fmtPrice(capVal * (riskVal / 100))})`;
      } else {
        const curLot = isXau ? state.simFixedLotXau : state.simFixedLotBtc;
        badge.textContent = `FIXED ${curLot} ${isXau ? "LOT" : "BTC"}`;
      }
    }
  }

  function runEquitySimulation(asset) {
    const isXau = state.activeSymbol === "XAUUSD";
    const pipSize = Number((asset.symbol && asset.symbol.pip_size) || (isXau ? 0.1 : 1.0));
    const initialCapital = Math.max(1, parseFloat($("sim-capital")?.value || "1000") || 1000);
    const riskPct = Math.max(0.05, Math.min(100, parseFloat($("sim-risk-pct")?.value || "1.0") || 1.0));
    const fixedLot = Math.max(0.001, isXau ? state.simFixedLotXau : state.simFixedLotBtc);
    const includeOpen = state.simIncludeOpen;

    // History signals arrive newest-first; sort chronologically oldest -> newest
    const chrono = [...(asset.history.signals || [])].reverse();
    const tfSec =
      state.tf === "1m"
        ? 60
        : state.tf === "5m"
        ? 300
        : state.tf === "15m"
        ? 900
        : state.tf === "30m"
        ? 1800
        : state.tf === "1h"
        ? 3600
        : 14400;

    let equity = initialCapital;
    let peak = initialCapital;
    let minEquity = initialCapital;
    let maxDdUsd = 0;
    let maxDdPct = 0;
    let wins = 0;
    let losses = 0;
    let winSumUsd = 0;
    let lossSumUsd = 0;
    let curWinStreak = 0;
    let curLossStreak = 0;
    let maxWinStreak = 0;
    let maxLossStreak = 0;
    let sizeSum = 0;
    let simCount = 0;
    let closedCount = 0;
    let openIncluded = 0;
    let blown = false;

    const points = [];
    const markers = [];
    const metaByTime = new Map();
    const bySignalKey = new Map();

    const firstTime = chrono.length ? Number(chrono[0].time) - tfSec : Math.floor(Date.now() / 1000) - tfSec;
    points.push({ time: firstTime, value: Number(initialCapital.toFixed(2)) });
    metaByTime.set(firstTime, {
      isStart: true,
      equityAfter: initialCapital,
      ddPct: 0,
      time: firstTime,
    });

    let lastPointTime = firstTime;

    chrono.forEach((s) => {
      const sigKey = `${s.time}:${s.index ?? ""}`;
      const isOpen = s.outcome === "OPEN";
      if (isOpen && !includeOpen) {
        bySignalKey.set(sigKey, { excluded: true, pnlUsd: 0, pnlPct: 0, equityAfter: equity, sizeText: "--" });
        return;
      }

      const eqBefore = equity;
      const slDistUsd = Math.max(Math.abs(Number(s.entry) - Number(s.sl)), 1e-6);
      let units = 0; // troy oz for XAUUSD, BTC qty for BTCUSD
      let pnlUsd = 0;

      if (eqBefore <= 0.01) {
        blown = true;
        units = 0;
        pnlUsd = 0;
      } else if (state.simMode === "fixed_lot") {
        units = isXau ? fixedLot * 100.0 : fixedLot;
        const pVal = isOpen ? Number(s.floating_pips ?? 0) : Number(s.realized_pips ?? 0);
        pnlUsd = pVal * pipSize * units;
      } else {
        const riskUsd =
          state.simMode === "compound"
            ? eqBefore * (riskPct / 100)
            : Math.min(eqBefore, initialCapital * (riskPct / 100));
        units = riskUsd / slDistUsd;
        if (isOpen) {
          pnlUsd = Number(s.floating_pips ?? 0) * pipSize * units;
        } else {
          const rMult =
            s.realized_r !== undefined && s.realized_r !== null
              ? Number(s.realized_r)
              : s.outcome === "SL"
              ? -1.0
              : 2.0;
          pnlUsd = riskUsd * rMult;
        }
      }

      let eqAfter = eqBefore + pnlUsd;
      if (eqAfter < 0) {
        eqAfter = 0;
        pnlUsd = -eqBefore;
        blown = true;
      }

      const pnlPct = eqBefore > 0 ? (pnlUsd / eqBefore) * 100 : 0;
      equity = eqAfter;
      peak = Math.max(peak, equity);
      minEquity = Math.min(minEquity, equity);
      const ddUsd = Math.max(0, peak - equity);
      const ddPct = peak > 0 ? (ddUsd / peak) * 100 : 0;
      if (ddUsd > maxDdUsd) maxDdUsd = ddUsd;
      if (ddPct > maxDdPct) maxDdPct = ddPct;

      const sizeNum = isXau ? units / 100.0 : units;
      const sizeText = isXau
        ? `${sizeNum < 0.01 ? sizeNum.toFixed(3) : sizeNum.toFixed(2)} Lot`
        : `${sizeNum.toFixed(4)} BTC`;
      sizeSum += sizeNum;
      simCount += 1;

      if (isOpen) {
        openIncluded += 1;
      } else {
        closedCount += 1;
        if (pnlUsd > 0) {
          wins += 1;
          winSumUsd += pnlUsd;
          curWinStreak += 1;
          curLossStreak = 0;
          maxWinStreak = Math.max(maxWinStreak, curWinStreak);
        } else if (pnlUsd < 0) {
          losses += 1;
          lossSumUsd += Math.abs(pnlUsd);
          curLossStreak += 1;
          curWinStreak = 0;
          maxLossStreak = Math.max(maxLossStreak, curLossStreak);
        }
      }

      let ptTime = Number(s.time);
      if (ptTime <= lastPointTime) ptTime = lastPointTime + 1;
      lastPointTime = ptTime;

      points.push({ time: ptTime, value: Number(equity.toFixed(2)) });
      markers.push({
        time: ptTime,
        position: pnlUsd >= 0 ? "aboveBar" : "belowBar",
        color: isOpen ? "#38bdf8" : pnlUsd >= 0 ? "#10b981" : "#f43f5e",
        shape: "circle",
        text: isOpen ? "OPEN" : s.outcome === "TP" ? "TP" : "SL",
      });

      const meta = {
        isStart: false,
        idx: simCount,
        dir: s.direction || "BUY",
        outcome: s.outcome,
        sizeText,
        pnlUsd,
        pnlPct,
        equityAfter: equity,
        ddPct,
        time: Number(s.time),
      };
      metaByTime.set(ptTime, meta);
      bySignalKey.set(sigKey, {
        excluded: false,
        pnlUsd,
        pnlPct,
        equityAfter: equity,
        sizeText,
      });
    });

    const netPnl = equity - initialCapital;
    const roiPct = initialCapital > 0 ? (netPnl / initialCapital) * 100 : 0;
    const recoveryFactor = maxDdUsd > 0 ? netPnl / maxDdUsd : netPnl > 0 ? 999 : 0;
    const expectancyUsd = closedCount > 0 ? (winSumUsd - lossSumUsd) / closedCount : 0;
    const avgWinUsd = wins > 0 ? winSumUsd / wins : null;
    const avgLossUsd = losses > 0 ? lossSumUsd / losses : null;
    const avgSize = simCount > 0 ? sizeSum / simCount : null;
    const avgSizeText =
      avgSize === null
        ? "--"
        : isXau
        ? `${avgSize < 0.01 ? avgSize.toFixed(3) : avgSize.toFixed(2)} Lot`
        : `${avgSize.toFixed(4)} BTC`;

    return {
      points,
      markers,
      metaByTime,
      bySignalKey,
      summary: {
        initialCapital,
        endEquity: equity,
        netPnl,
        roiPct,
        maxDdUsd,
        maxDdPct,
        peakEquity: peak,
        minEquity,
        recoveryFactor,
        expectancyUsd,
        avgWinUsd,
        avgLossUsd,
        maxWinStreak,
        maxLossStreak,
        avgSizeText,
        simCount,
        closedCount,
        openIncluded,
        wins,
        losses,
        blown,
      },
    };
  }

  function renderEquitySimulation(asset) {
    syncSimModeUi();
    const sim = runEquitySimulation(asset);
    const sm = sim.summary;
    const isUp = sm.netPnl >= 0;

    // 6-Card Equity KPI Strip
    const endEl = $("sim-end-equity");
    if (endEl) {
      endEl.textContent = `$${fmtPrice(sm.endEquity)}`;
      endEl.style.color = sm.netPnl > 0 ? "#34d399" : sm.netPnl < 0 ? "#fb7185" : "#e2e8f0";
      const hiCard = endEl.closest(".equity-kpi-card");
      if (hiCard) hiCard.classList.toggle("down", sm.netPnl < 0);
    }
    if ($("sim-start-sub")) {
      $("sim-start-sub").textContent = sm.blown
        ? `⚠️ Margin habis (Modal $${fmtPrice(sm.initialCapital)})`
        : `Modal Awal: $${fmtPrice(sm.initialCapital)}`;
    }

    const netEl = $("sim-net-pnl");
    if (netEl) {
      const sign = sm.netPnl >= 0 ? "+" : "-";
      const pctSign = sm.roiPct >= 0 ? "+" : "";
      netEl.textContent = `${sign}$${fmtPrice(Math.abs(sm.netPnl))} (${pctSign}${sm.roiPct.toFixed(2)}%)`;
      netEl.style.color = sm.netPnl > 0 ? "#34d399" : sm.netPnl < 0 ? "#fb7185" : "#94a3b8";
    }
    if ($("sim-roi-sub")) {
      const openTxt = sm.openIncluded ? ` + ${sm.openIncluded} open` : "";
      $("sim-roi-sub").textContent = `${sm.closedCount} closed${openTxt} disimulasikan`;
    }

    if ($("sim-max-dd")) {
      $("sim-max-dd").textContent = `-${sm.maxDdPct.toFixed(2)}%`;
      $("sim-max-dd").style.color = sm.maxDdPct > 15 ? "#f43f5e" : sm.maxDdPct > 5 ? "#fb923c" : "#fb7185";
    }
    if ($("sim-max-dd-usd")) {
      $("sim-max-dd-usd").textContent = `-$${fmtPrice(sm.maxDdUsd)} dari puncak`;
    }

    if ($("sim-peak-low")) {
      $("sim-peak-low").textContent = `$${fmtPrice(sm.peakEquity, 0)} / $${fmtPrice(sm.minEquity, 0)}`;
    }
    if ($("sim-recovery-sub")) {
      const rfTxt = sm.simCount === 0 ? "--" : sm.recoveryFactor >= 99 ? "∞ (0 DD)" : `${sm.recoveryFactor.toFixed(2)}x`;
      $("sim-recovery-sub").textContent = `Recovery Factor: ${rfTxt}`;
    }

    const expEl = $("sim-expectancy");
    if (expEl) {
      const expSign = sm.expectancyUsd >= 0 ? "+" : "-";
      expEl.textContent = sm.closedCount > 0 ? `${expSign}$${fmtPrice(Math.abs(sm.expectancyUsd))}` : "--";
      expEl.style.color = sm.expectancyUsd > 0 ? "#34d399" : sm.expectancyUsd < 0 ? "#fb7185" : "#94a3b8";
    }
    if ($("sim-avg-wl")) {
      const aw = sm.avgWinUsd !== null ? `+$${fmtPrice(sm.avgWinUsd)}` : "--";
      const al = sm.avgLossUsd !== null ? `-$${fmtPrice(sm.avgLossUsd)}` : "--";
      $("sim-avg-wl").textContent = `Avg W: ${aw} • Avg L: ${al}`;
    }

    if ($("sim-streak")) {
      $("sim-streak").textContent = `${sm.maxWinStreak}W / ${sm.maxLossStreak}L max`;
    }
    if ($("sim-avg-lot")) {
      $("sim-avg-lot").textContent = `Avg Size: ${sm.avgSizeText}`;
    }

    // Update hover summary defaults
    const netSign = sm.netPnl >= 0 ? "+" : "-";
    const pctSign = sm.roiPct >= 0 ? "+" : "";
    const endCol = isUp ? "#34d399" : "#fb7185";
    lastEquitySummaryHtml = {
      left:
        sm.simCount > 0
          ? `<strong style="color:#e2e8f0">Kurva ${sm.simCount} Trade</strong> (${sm.wins}W / ${sm.losses}L) • Arahkan kursor untuk detail`
          : `Belum ada trade tereksekusi di window ini`,
      right:
        sm.simCount > 0
          ? `Modal $${fmtPrice(sm.initialCapital)} → <strong style="color:${endCol}">$${fmtPrice(sm.endEquity)} (${netSign}$${fmtPrice(Math.abs(sm.netPnl))} / ${pctSign}${sm.roiPct.toFixed(2)}%)</strong>`
          : `Modal Awal: <strong>$${fmtPrice(sm.initialCapital)}</strong>`,
    };
    if ($("sim-hover-title")) $("sim-hover-title").innerHTML = lastEquitySummaryHtml.left;
    if ($("sim-hover-metrics")) $("sim-hover-metrics").innerHTML = lastEquitySummaryHtml.right;

    // Render BaselineSeries Equity Curve
    const emptyEl = $("equity-empty-overlay");
    if (emptyEl) emptyEl.style.display = sm.simCount === 0 ? "flex" : "none";

    equityPointMeta = sim.metaByTime;
    if (equityChart && equitySeries) {
      equitySeries.applyOptions({
        baseValue: { type: "price", price: sm.initialCapital },
      });
      if (equityBaselineLine) {
        try {
          equitySeries.removePriceLine(equityBaselineLine);
        } catch (_) {}
        equityBaselineLine = null;
      }
      equityBaselineLine = equitySeries.createPriceLine({
        price: sm.initialCapital,
        color: "rgba(148, 163, 184, 0.55)",
        lineWidth: 1,
        lineStyle: LightweightCharts.LineStyle.Dashed,
        axisLabelVisible: true,
        title: "MODAL",
      });

      if (sm.simCount > 0) {
        equitySeries.setData(sim.points);
        equitySeries.setMarkers(sim.markers);
        equityChart.timeScale().fitContent();
      } else {
        equitySeries.setData([]);
        equitySeries.setMarkers([]);
      }
    }

    return sim;
  }

  function renderHistory(asset) {
    const h = asset.history;
    const st = h.stats;
    const pUnit = st.pip_unit || asset.symbol.pip_unit;
    const isPips = pUnit === "pips";
    const wr = st.win_rate_tp1 !== null ? `${st.win_rate_tp1.toFixed(1)}%` : "N/A";
    let sideChips = "";
    if (st.side_split) {
      const bSp = st.side_split.BUY;
      const sSp = st.side_split.SELL;
      sideChips = `
        <span class="stat-chip">BUY: <strong style="color:#34d399">${bSp.wins}W/${bSp.losses}L (${fmtPips(bSp.net_pips ?? 0, pUnit, true)})</strong></span>
        <span class="stat-chip">SELL: <strong style="color:#fb7185">${sSp.wins}W/${sSp.losses}L (${fmtPips(sSp.net_pips ?? 0, pUnit, true)})</strong></span>
      `;
    }
    let extraChips = "";
    if (st.model_split) {
      const cSp = st.model_split.CONTINUATION;
      const rSp = st.model_split.REVERSAL;
      const cWr = cSp.win_rate !== null ? `${cSp.win_rate}%` : "N/A";
      const rWr = rSp.win_rate !== null ? `${rSp.win_rate}%` : "N/A";
      const fbr = st.false_breakout_rate !== null ? `${st.false_breakout_rate}%` : "N/A";
      extraChips = `
        <span class="stat-chip">Cont: <strong>${cSp.wins}W/${cSp.losses}L (${cWr})</strong></span>
        <span class="stat-chip">Rev: <strong>${rSp.wins}W/${rSp.losses}L (${rWr})</strong></span>
        <span class="stat-chip">H1 False BO: <strong>${fbr}</strong></span>
      `;
    }
    $("hist-stats").innerHTML = `
      <span class="stat-chip">Strategi: <strong>${modeDisplayLabel(state.mode)}</strong></span>
      <span class="stat-chip">Window: <strong>${st.window_bars} bar</strong></span>
      ${sideChips}
      ${extraChips}
    `;

    // 6-Card Performance KPI Grid (Total TP Pips & Total SL Pips!)
    const kpiWr = $("kpi-wr");
    kpiWr.textContent = wr;
    kpiWr.style.color = wrColor(st.win_rate_tp1);
    $("kpi-wr-sub").textContent = `${st.hit_tp ?? st.hit_tp1} Win / ${st.stopped} Loss`;

    $("kpi-total").textContent = String(st.total_trades);
    $("kpi-total-sub").textContent = `${st.closed_trades} closed • ${st.open} open`;

    const tpPips = Number(st.total_tp_pips ?? 0);
    const slPips = Number(st.total_sl_pips ?? 0);
    const netPips = Number(st.net_pips ?? 0);

    $("kpi-tp-lbl").textContent = isPips ? "Total TP Pips" : "Total TP (USD)";
    $("kpi-tp-pips").textContent = fmtPips(tpPips, pUnit, true);
    $("kpi-tp-sub").textContent = `${st.hit_tp ?? st.hit_tp1} trade kena TP (1:2)`;

    $("kpi-sl-lbl").textContent = isPips ? "Total SL Pips" : "Total SL (USD)";
    $("kpi-sl-pips").textContent = slPips > 0 ? fmtPips(-slPips, pUnit, true) : fmtPips(0, pUnit, false);
    $("kpi-sl-sub").textContent = `${st.stopped} trade kena SL`;

    $("kpi-net-lbl").textContent = isPips ? "Net Pips" : "Net Profit (USD)";
    const kpiNet = $("kpi-netr");
    kpiNet.textContent = fmtPips(netPips, pUnit, true);
    kpiNet.style.color = netPips > 0 ? "#34d399" : netPips < 0 ? "#fb7185" : "#94a3b8";

    const kpiPf = $("kpi-pf");
    kpiPf.textContent = fmtPf(st.profit_factor);
    kpiPf.style.color =
      st.profit_factor === null ? "#94a3b8" : st.profit_factor >= 1.5 ? "#34d399" : st.profit_factor >= 1.0 ? "#fcd34d" : "#fb7185";

    $("hist-outcome-th").textContent = isPips ? "Hasil (Pips)" : "Hasil (USD)";

    // Run & Render Equity Curve Simulation synced with exact backtest trades
    const sim = renderEquitySimulation(asset);

    const tbody = $("hist-tbody");
    if (!h.signals.length) {
      const dirTxt = state.direction === "both" ? "BUY / SELL" : state.direction.toUpperCase();
      tbody.innerHTML = `<tr><td colspan="9" class="empty-state">Belum ada signal ${dirTxt} pada ${st.window_bars} candle terakhir untuk mode <strong>${modeDisplayLabel(state.mode)}</strong> (${asset.tf_label}). Coba timeframe lain atau mode lain.</td></tr>`;
      return;
    }

    tbody.innerHTML = h.signals
      .map((s) => {
        const ocClass = s.outcome === "SL" ? "loss" : s.outcome === "OPEN" ? "open" : "win";
        const badgeClass = s.verdict_code || (s.direction === "SELL" ? "sell" : "buy");
        const tpPrice = s.tp ?? s.tp1;
        const pVal = s.outcome === "OPEN" ? Number(s.floating_pips ?? 0) : Number(s.realized_pips ?? 0);
        const ocLabel = `${s.outcome} (${fmtPips(pVal, pUnit, true)})`;

        const sigKey = `${s.time}:${s.index ?? ""}`;
        const rowSim = sim.bySignalKey.get(sigKey);
        let simCellHtml = `<span style="color:var(--text-muted)">--</span>`;
        if (rowSim) {
          if (rowSim.excluded) {
            simCellHtml = `<div class="sim-pnl-cell mono"><span style="color:var(--text-muted)">OPEN (skip)</span><span class="sim-pnl-sub">Saldo $${fmtPrice(rowSim.equityAfter)}</span></div>`;
          } else {
            const pCol = rowSim.pnlUsd > 0 ? "#34d399" : rowSim.pnlUsd < 0 ? "#fb7185" : "#94a3b8";
            const pSign = rowSim.pnlUsd >= 0 ? "+" : "-";
            simCellHtml = `<div class="sim-pnl-cell mono"><strong style="color:${pCol}">${pSign}$${fmtPrice(Math.abs(rowSim.pnlUsd))}</strong><span class="sim-pnl-sub">${rowSim.sizeText} • $${fmtPrice(rowSim.equityAfter)}</span></div>`;
          }
        }

        return `
          <tr data-time="${s.time}" title="Klik untuk lihat candle di Signal Box Chart • SL ${s.sl_pips} / TP ${s.tp_pips} ${pUnit}">
            <td class="mono">${fmtWib(s.time)}</td>
            <td><span class="verdict-badge ${badgeClass}" style="padding:2px 8px; font-size:10.5px;">${s.verdict}</span></td>
            <td class="mono" style="font-weight:700;">${s.score}</td>
            <td class="mono">${fmtPrice(s.entry)}</td>
            <td class="mono" style="color:#fb7185">${fmtPrice(s.sl)}</td>
            <td class="mono" style="color:#34d399">${fmtPrice(tpPrice)}</td>
            <td style="color:var(--text-secondary)">${s.pattern}</td>
            <td><span class="outcome-pill ${ocClass} mono" title="SL ${s.sl_pips} ${pUnit} | TP ${s.tp_pips} ${pUnit}">${ocLabel}</span></td>
            <td>${simCellHtml}</td>
          </tr>
        `;
      })
      .join("");

    // Click row -> focus candle in Signal Box Chart
    tbody.querySelectorAll("tr[data-time]").forEach((row) => {
      row.addEventListener("click", () => {
        const ts = Number(row.dataset.time);
        if (state.chartEngine !== "overlay") {
          state.chartEngine = "overlay";
          localStorage.setItem("sig_chart_engine", "overlay");
          applyChartEngineVisibility();
        }
        if (priceChart && ts) {
          const tfSec = state.tf === "1m" ? 60 : state.tf === "5m" ? 300 : state.tf === "15m" ? 900 : state.tf === "30m" ? 1800 : state.tf === "1h" ? 3600 : 14400;
          const span = tfSec * 35;
          setTimeout(() => {
            priceChart.timeScale().setVisibleRange({ from: ts - span / 2, to: ts + span / 2 });
          }, 40);
        }
      });
    });
  }

  // ---------- Lot Size & Risk Calculator ----------
  function updateCalculator() {
    if (!state.data) return;
    const asset = state.data.assets[state.activeSymbol];
    const dir = asset.signal.direction || "BUY";
    const isSell = dir === "SELL";
    const tp = asset.signal.trade_plan;
    const balance = Math.max(0, parseFloat($("calc-balance").value) || 0);
    const riskPct = Math.max(0.05, parseFloat($("calc-risk-pct").value) || 1.0);
    localStorage.setItem("sig_balance", String(balance));
    localStorage.setItem("sig_risk_pct", String(riskPct));

    const riskUsd = balance * (riskPct / 100);
    const isLocked = Boolean(asset.signal.locked_active);
    const entry = state.entryMode === "limit" && !isLocked ? tp.limit_entry_mid : tp.entry_market;
    const sl = tp.sl.price;
    const tpObj = tp.tp || tp.tp1;
    const riskDistUsd = Math.max(Math.abs(entry - sl), 1e-6);

    const units = riskDistUsd > 0 ? riskUsd / riskDistUsd : 0; // oz for XAU, BTC qty for BTC

    if (state.activeSymbol === "XAUUSD") {
      // Standard Forex Gold Lot: 1.00 lot = 100 oz ($1 move = $100/lot)
      const lots = units / 100.0;
      const lotsDisplay = lots < 0.01 ? lots.toFixed(3) : lots.toFixed(2);
      $("calc-size-label").textContent = `REKOMENDASI LOT ${dir} XAUUSD`;
      $("calc-size-val").textContent = `${lotsDisplay} Lot`;
      $("calc-size-sub").textContent = `≈ ${units.toFixed(2)} troy oz (1 lot = 100 oz)`;
      const slPips = (riskDistUsd / 0.1).toFixed(1);
      $("calc-sl-pips").textContent = `Jarak SL: ${slPips} pips ($${fmtPrice(riskDistUsd)})`;
    } else {
      const notional = units * entry;
      $("calc-size-label").textContent = `REKOMENDASI POSISI ${dir} BTC`;
      $("calc-size-val").textContent = `${units.toFixed(4)} BTC`;
      $("calc-size-sub").textContent = `Nilai Posisi ≈ $${fmtPrice(notional)} (${(notional / Math.max(balance, 1)).toFixed(1)}x lev)`;
      $("calc-sl-pips").textContent = `Jarak SL: $${fmtPrice(riskDistUsd)} (${((riskDistUsd / entry) * 100).toFixed(2)}%)`;
    }

    $("calc-risk-usd").textContent = `-$${fmtPrice(riskUsd)}`;
    const rewardDistUsd = Math.max(0, isSell ? entry - tpObj.price : tpObj.price - entry);
    const tpUsd = rewardDistUsd * units;
    const actualRr = riskDistUsd > 0 ? rewardDistUsd / riskDistUsd : 0;

    $("calc-tp-usd").textContent = `+$${fmtPrice(tpUsd)}`;
    $("calc-rr-val").textContent = `1 : ${actualRr.toFixed(2)}`;
  }

  // ---------- Session Pill & Clock ----------
  function renderSessions(sessions) {
    if (!sessions) return;
    const pill = $("session-pill");
    const activeTxt = sessions.active_sessions.length ? sessions.active_sessions.join(" + ") : "Off-Peak";
    pill.textContent = sessions.is_overlap ? `🔥 London–NY Overlap` : `Sesi: ${activeTxt}`;
    pill.title = sessions.note;
    pill.className = `session-pill ${sessions.quality}`;
  }

  function tickWibClock() {
    const now = new Date();
    const s = new Intl.DateTimeFormat("en-GB", {
      timeZone: "Asia/Jakarta",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    }).format(now);
    $("wib-clock").textContent = `${s} WIB`;
  }

  // ---------- Alert Notification Check ----------
  function checkSignalAlerts(data) {
    ["BTCUSD", "XAUUSD"].forEach((sym) => {
      const a = data.assets[sym];
      const code = a.signal.verdict_code;
      if (code === "buy" || code === "strong_buy" || code === "sell" || code === "strong_sell") {
        const isSell = code === "sell" || code === "strong_sell";
        const key = `${sym}:${state.tf}:${state.mode}:${state.direction}:${code}:${a.signal.trade_plan.entry_market.toFixed(0)}`;
        if (state.lastAlertKey[sym] !== key) {
          state.lastAlertKey[sym] = key;
          playSignalChime(code === "strong_buy" || code === "strong_sell", isSell ? "SELL" : "BUY");
          const icon = isSell ? "📉" : "🚀";
          showToast(`${icon} ${a.symbol.short} ${a.signal.verdict} (${a.signal.score}/100) @ $${fmtPrice(a.ticker.last)}`);
        }
      }
    });
  }

  // ---------- Main Data Fetch ----------
  async function fetchDashboard(fitChart = false) {
    if (state.isFetching) return;
    state.isFetching = true;
    const refreshBtn = $("btn-refresh");
    refreshBtn.textContent = "Loading...";

    try {
      const url = `/api/dashboard?symbol=${encodeURIComponent(state.activeSymbol)}&tf=${encodeURIComponent(state.tf)}&mode=${encodeURIComponent(state.mode)}&dir=${encodeURIComponent(state.direction)}`;
      const resp = await fetch(url);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      if (data.error) throw new Error(data.error);

      state.data = data;
      renderSessions(data.sessions);
      renderHeroCard("btc", data.assets.BTCUSD);
      renderHeroCard("xau", data.assets.XAUUSD);

      // Update active card highlight
      $("card-BTCUSD").classList.toggle("selected", state.activeSymbol === "BTCUSD");
      $("card-XAUUSD").classList.toggle("selected", state.activeSymbol === "XAUUSD");

      const activeAsset = data.assets[state.activeSymbol];
      renderChart(activeAsset);
      renderDetails(activeAsset);

      if (fitChart && priceChart) {
        priceChart.timeScale().fitContent();
      }
      checkSignalAlerts(data);
    } catch (err) {
      console.error("Dashboard fetch error:", err);
      showToast(`Gagal memuat data live: ${err.message}`);
    } finally {
      state.isFetching = false;
      refreshBtn.textContent = "Refresh";
      state.countdown = state.refreshIntervalSec;
    }
  }

  // ---------- Copy Setup to Clipboard ----------
  function copySetupText() {
    if (!state.data) return;
    const a = state.data.assets[state.activeSymbol];
    const sig = a.signal;
    const dir = sig.direction || "BUY";
    const isSell = dir === "SELL";
    const tp = sig.trade_plan;
    const st = a.history.stats;
    const unit = a.symbol.pip_unit;
    const wr = st.win_rate_tp1 !== null ? `${st.win_rate_tp1.toFixed(1)}%` : "N/A";
    const tpObj = tp.tp || tp.tp1;
    const pUnit = st.pip_unit || unit;
    const slSign = isSell ? "+" : "-";
    const tpSign = isSell ? "-" : "+";
    const icon = isSell ? "📉" : "📊";
    const text = [
      `${icon} ${dir} LIMIT ENTRY PLAN — ${a.symbol.tv_symbol || a.symbol.short} (${a.tf_label} | ${modeDisplayLabel(state.mode)})`,
      `Status: ${sig.verdict} (Score ${sig.score}/100)`,
      `Backtest (${st.window_bars} bar): WR ${wr} | ${st.hit_tp ?? st.hit_tp1}W/${st.stopped}L | Total TP ${fmtPips(st.total_tp_pips ?? 0, pUnit, true)} | Total SL ${fmtPips(-(st.total_sl_pips ?? 0), pUnit, true)} | Net ${fmtPips(st.net_pips ?? 0, pUnit, true)}`,
      `${isSell ? "Sell" : "Buy"} Limit Entry (Mid): $${fmtPrice(tp.entry_ref || tp.limit_entry_mid)}`,
      `${isSell ? "Sell" : "Buy"} Limit Zone (Cicil): $${fmtPrice(tp.limit_zone_low)} – $${fmtPrice(tp.limit_zone_high)}`,
      `Stop Loss (${tp.sl_style || "SL"} ${tp.sl_atr_mult || ""}x ATR): $${fmtPrice(tp.sl.price)} (${slSign}${tp.sl.pips} ${unit})`,
      `Target TP (1:2 • 100%): $${fmtPrice(tpObj.price)} (${tpSign}${tpObj.pips} ${unit})`,
      `Note: ${sig.verdict_hint}`,
    ].join("\n");

    navigator.clipboard
      .writeText(text)
      .then(() => showToast(`Setup ${dir} ${a.symbol.short} disalin ke clipboard!`))
      .catch(() => showToast("Gagal menyalin ke clipboard"));
  }

  // ---------- Wire Events ----------
  function bindEvents() {
    // Restore saved inputs (sync Calculator & Equity Simulator defaults)
    const savedBal = localStorage.getItem("sig_balance");
    const savedRisk = localStorage.getItem("sig_risk_pct");
    if (savedBal) {
      $("calc-balance").value = savedBal;
      if ($("sim-capital")) $("sim-capital").value = savedBal;
    }
    if (savedRisk) {
      $("calc-risk-pct").value = savedRisk;
      if ($("sim-risk-pct")) $("sim-risk-pct").value = savedRisk;
    }
    if ($("sim-include-open")) {
      $("sim-include-open").checked = state.simIncludeOpen;
    }
    syncSimModeUi();

    // Direction selector (ALL / BUY / SELL)
    document.querySelectorAll("#dir-group button").forEach((b) => {
      b.classList.toggle("active", b.dataset.dir === state.direction);
      b.addEventListener("click", () => {
        state.direction = b.dataset.dir;
        localStorage.setItem("sig_dir", state.direction);
        document.querySelectorAll("#dir-group button").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        fetchDashboard(false);
      });
    });

    // Sync initial toggle button active states
    document.querySelectorAll("#tf-group button").forEach((b) => {
      b.classList.toggle("active", b.dataset.tf === state.tf);
      b.addEventListener("click", () => {
        state.tf = b.dataset.tf;
        localStorage.setItem("sig_tf", state.tf);
        document.querySelectorAll("#tf-group button").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        fetchDashboard(true);
      });
    });

    document.querySelectorAll("#mode-group button").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === state.mode);
      b.addEventListener("click", () => {
        state.mode = b.dataset.mode;
        localStorage.setItem("sig_mode_v2", state.mode);
        document.querySelectorAll("#mode-group button").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        fetchDashboard(false);
      });
    });

    // Asset card clicks
    ["BTCUSD", "XAUUSD"].forEach((sym) => {
      $(`card-${sym}`).addEventListener("click", () => {
        if (state.activeSymbol === sym) return;
        state.activeSymbol = sym;
        localStorage.setItem("sig_symbol", sym);
        fetchDashboard(true);
      });
    });

    // Chart Engine Switcher (TradingView IC Markets vs Signal Box Overlay)
    applyChartEngineVisibility();
    document.querySelectorAll("#chart-engine-group button").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.chartEngine = btn.dataset.engine;
        localStorage.setItem("sig_chart_engine", state.chartEngine);
        applyChartEngineVisibility();
        if (state.data) {
          renderTradingViewWidget(state.data.assets[state.activeSymbol]);
        }
      });
    });

    // Chart overlay toggles
    document.querySelectorAll("#chart-toggles .toggle-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        const layer = btn.dataset.layer;
        state.layers[layer] = !state.layers[layer];
        btn.classList.toggle("on", state.layers[layer]);
        if (state.data) renderChart(state.data.assets[state.activeSymbol]);
      });
    });

    // Sound toggle
    const updateSoundUi = () => {
      $("btn-sound").classList.toggle("active", state.soundEnabled);
      $("sound-icon").textContent = state.soundEnabled ? "🔔" : "🔕";
    };
    updateSoundUi();
    $("btn-sound").addEventListener("click", () => {
      state.soundEnabled = !state.soundEnabled;
      localStorage.setItem("sig_sound", state.soundEnabled ? "1" : "0");
      updateSoundUi();
      if (state.soundEnabled) {
        playSignalChime(false, "BUY");
        showToast("Alarm suara BUY & SELL aktif 🔔");
      } else {
        showToast("Alarm suara dimatikan");
      }
    });

    // Auto refresh toggle
    $("btn-auto").addEventListener("click", () => {
      state.autoRefresh = !state.autoRefresh;
      $("btn-auto").classList.toggle("active", state.autoRefresh);
      $("auto-label").textContent = state.autoRefresh ? `${state.countdown}s` : "PAUSED";
    });

    $("btn-refresh").addEventListener("click", () => fetchDashboard(false));
    $("btn-copy-setup").addEventListener("click", copySetupText);

    // Helper to re-render Equity Simulator + History PnL column immediately on input changes
    const rerenderSim = () => {
      syncSimModeUi();
      if (state.data && state.data.assets[state.activeSymbol]) {
        renderHistory(state.data.assets[state.activeSymbol]);
      }
    };

    // Calculator events (synced bidirectionally with Equity Simulator)
    $("calc-balance").addEventListener("input", () => {
      if ($("sim-capital")) $("sim-capital").value = $("calc-balance").value;
      updateCalculator();
      rerenderSim();
    });
    $("calc-risk-pct").addEventListener("input", () => {
      if ($("sim-risk-pct")) $("sim-risk-pct").value = $("calc-risk-pct").value;
      document.querySelectorAll("#risk-presets .preset-btn").forEach((x) => {
        x.classList.toggle("active", parseFloat(x.dataset.risk) === parseFloat($("calc-risk-pct").value));
      });
      updateCalculator();
      rerenderSim();
    });
    document.querySelectorAll("#risk-presets .preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("calc-risk-pct").value = btn.dataset.risk;
        if ($("sim-risk-pct")) $("sim-risk-pct").value = btn.dataset.risk;
        document.querySelectorAll("#risk-presets .preset-btn").forEach((x) => x.classList.remove("active"));
        btn.classList.add("active");
        updateCalculator();
        rerenderSim();
      });
    });
    document.querySelectorAll("#entry-mode-group button").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.entryMode = btn.dataset.entry;
        document.querySelectorAll("#entry-mode-group button").forEach((x) => x.classList.remove("active"));
        btn.classList.add("active");
        updateCalculator();
      });
    });

    // Equity Curve Simulator events
    document.querySelectorAll("#sim-mode-group button").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.simMode = btn.dataset.simmode;
        localStorage.setItem("sig_sim_mode", state.simMode);
        rerenderSim();
      });
    });

    if ($("sim-capital")) {
      $("sim-capital").addEventListener("input", () => {
        $("calc-balance").value = $("sim-capital").value;
        updateCalculator();
        rerenderSim();
      });
    }
    document.querySelectorAll("#sim-cap-presets .sim-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        if ($("sim-capital")) $("sim-capital").value = btn.dataset.cap;
        $("calc-balance").value = btn.dataset.cap;
        updateCalculator();
        rerenderSim();
      });
    });

    if ($("sim-risk-pct")) {
      $("sim-risk-pct").addEventListener("input", () => {
        $("calc-risk-pct").value = $("sim-risk-pct").value;
        document.querySelectorAll("#risk-presets .preset-btn").forEach((x) => {
          x.classList.toggle("active", parseFloat(x.dataset.risk) === parseFloat($("sim-risk-pct").value));
        });
        updateCalculator();
        rerenderSim();
      });
    }
    document.querySelectorAll("#sim-risk-presets .sim-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        if ($("sim-risk-pct")) $("sim-risk-pct").value = btn.dataset.simrisk;
        $("calc-risk-pct").value = btn.dataset.simrisk;
        document.querySelectorAll("#risk-presets .preset-btn").forEach((x) => {
          x.classList.toggle("active", parseFloat(x.dataset.risk) === parseFloat(btn.dataset.simrisk));
        });
        updateCalculator();
        rerenderSim();
      });
    });

    if ($("sim-fixed-lot")) {
      $("sim-fixed-lot").addEventListener("input", () => {
        const val = Math.max(0.001, parseFloat($("sim-fixed-lot").value) || 0.01);
        if (state.activeSymbol === "XAUUSD") {
          state.simFixedLotXau = val;
          localStorage.setItem("sig_sim_lot_xau", String(val));
        } else {
          state.simFixedLotBtc = val;
          localStorage.setItem("sig_sim_lot_btc", String(val));
        }
        rerenderSim();
      });
    }
    document.querySelectorAll("#sim-lot-presets .sim-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        const val = parseFloat(btn.dataset.simlot) || 0.05;
        if ($("sim-fixed-lot")) $("sim-fixed-lot").value = String(val);
        if (state.activeSymbol === "XAUUSD") {
          state.simFixedLotXau = val;
          localStorage.setItem("sig_sim_lot_xau", String(val));
        } else {
          state.simFixedLotBtc = val;
          localStorage.setItem("sig_sim_lot_btc", String(val));
        }
        rerenderSim();
      });
    });

    if ($("sim-include-open")) {
      $("sim-include-open").addEventListener("change", () => {
        state.simIncludeOpen = $("sim-include-open").checked;
        localStorage.setItem("sig_sim_open", state.simIncludeOpen ? "1" : "0");
        rerenderSim();
      });
    }
  }

  // ---------- Boot ----------
  window.addEventListener("DOMContentLoaded", () => {
    initCharts();
    bindEvents();
    tickWibClock();
    setInterval(tickWibClock, 1000);

    fetchDashboard(true);

    setInterval(() => {
      if (!state.autoRefresh) return;
      state.countdown -= 1;
      if (state.countdown <= 0) {
        state.countdown = state.refreshIntervalSec;
        fetchDashboard(false);
      }
      $("auto-label").textContent = `${state.countdown}s`;
    }, 1000);
  });
})();
