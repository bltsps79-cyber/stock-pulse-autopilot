(() => {
  const IS_STATIC_PAGES =
    window.location.hostname.endsWith("github.io") || window.location.protocol === "file:";

  const state = {
    data: null,
    activeView: "autopilot",
    selectedSymbol: null,
    chartRange: "3mo",
    alertFilter: "all",
    newsFilter: "all",
    smartMoneyTab: "form4",
    overlays: { sma: true, bb: true, sr: true },
    nextScanAt: null,
    chartCache: {},
    smartMoneyCache: {},
    autopilotData: null,
    apTab: "portfolios",
    selectedPortfolioId: "S10",
    apSort: "id",
    apActionFilter: "all",
    apNewsFilter: "all",
  };

  // TradingView Lightweight Charts instances
  let priceChart = null;
  let candleSeries = null;
  let volumeSeries = null;
  let sma20Series = null;
  let sma50Series = null;
  let bbUpperSeries = null;
  let bbLowerSeries = null;
  let srPriceLines = [];

  let rsiChart = null;
  let rsiSeries = null;

  const $ = (id) => document.getElementById(id);

  function fmtNum(v, digits = 2, prefix = "", suffix = "") {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
    return `${prefix}${Number(v).toFixed(digits)}${suffix}`;
  }

  function fmtSignedPct(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
    const n = Number(v);
    return `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`;
  }

  function fmtMarketCap(v) {
    if (!v) return "--";
    if (v >= 1e12) return `$${(v / 1e12).toFixed(2)}T`;
    if (v >= 1e9) return `$${(v / 1e9).toFixed(1)}B`;
    if (v >= 1e6) return `$${(v / 1e6).toFixed(1)}M`;
    return `$${v}`;
  }

  function fmtTimeAgo(iso) {
    if (!iso) return "";
    const diffSec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
    if (diffSec < 60) return `${diffSec} 秒前`;
    if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分鐘前`;
    if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小時前`;
    return `${Math.floor(diffSec / 86400)} 天前`;
  }

  function dirClass(v) {
    if (v === null || v === undefined) return "flat";
    return v > 0 ? "up" : v < 0 ? "down" : "flat";
  }

  function buildSparklineSvg(points, isUp) {
    if (!points || points.length < 2) return "";
    const w = 54;
    const h = 22;
    const min = Math.min(...points);
    const max = Math.max(...points);
    const span = max - min || 1;
    const coords = points
      .map((p, i) => {
        const x = (i / (points.length - 1)) * w;
        const y = h - ((p - min) / span) * (h - 4) - 2;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
    const stroke = isUp ? "#10b981" : "#ef4444";
    return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline fill="none" stroke="${stroke}" stroke-width="1.6" points="${coords}" /></svg>`;
  }

  function initCharts() {
    if (typeof LightweightCharts === "undefined") return;

    const commonOpts = {
      layout: {
        background: { color: "#121720" },
        textColor: "#8b98ac",
        fontFamily: "JetBrains Mono, monospace",
        fontSize: 11,
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: "rgba(31, 40, 54, 0.55)" },
        horzLines: { color: "rgba(31, 40, 54, 0.55)" },
      },
      crosshair: {
        mode: LightweightCharts.CrosshairMode.Normal,
      },
      rightPriceScale: {
        borderColor: "#1f2836",
      },
      timeScale: {
        borderColor: "#1f2836",
        timeVisible: true,
        secondsVisible: false,
      },
    };

    const priceContainer = $("price-chart");
    priceChart = LightweightCharts.createChart(priceContainer, {
      ...commonOpts,
      width: priceContainer.clientWidth,
      height: 310,
    });

    candleSeries = priceChart.addCandlestickSeries({
      upColor: "#10b981",
      downColor: "#ef4444",
      borderUpColor: "#10b981",
      borderDownColor: "#ef4444",
      wickUpColor: "#10b981",
      wickDownColor: "#ef4444",
    });

    volumeSeries = priceChart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "",
    });
    volumeSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.82, bottom: 0 },
    });

    sma20Series = priceChart.addLineSeries({
      color: "#38bdf8",
      lineWidth: 1.5,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    sma50Series = priceChart.addLineSeries({
      color: "#f59e0b",
      lineWidth: 1.5,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    bbUpperSeries = priceChart.addLineSeries({
      color: "rgba(154, 167, 184, 0.45)",
      lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dashed,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    bbLowerSeries = priceChart.addLineSeries({
      color: "rgba(154, 167, 184, 0.45)",
      lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dashed,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    const rsiContainer = $("rsi-chart");
    rsiChart = LightweightCharts.createChart(rsiContainer, {
      ...commonOpts,
      width: rsiContainer.clientWidth,
      height: 100,
    });

    rsiSeries = rsiChart.addLineSeries({
      color: "#38bdf8",
      lineWidth: 1.6,
      priceLineVisible: false,
    });

    rsiSeries.createPriceLine({
      price: 70,
      color: "rgba(239, 68, 68, 0.55)",
      lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dotted,
      axisLabelVisible: true,
      title: "超買 70",
    });
    rsiSeries.createPriceLine({
      price: 30,
      color: "rgba(16, 185, 129, 0.55)",
      lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dotted,
      axisLabelVisible: true,
      title: "超賣 30",
    });

    // Resize observer
    const ro = new ResizeObserver(() => {
      if (priceChart && priceContainer.clientWidth > 0) {
        priceChart.applyOptions({ width: priceContainer.clientWidth });
      }
      if (rsiChart && rsiContainer.clientWidth > 0) {
        rsiChart.applyOptions({ width: rsiContainer.clientWidth });
      }
    });
    ro.observe(priceContainer);
  }

  async function loadChart(symbol, range, force = false) {
    if (!symbol || !priceChart) return;
    const key = `${symbol}:${range}`;
    let payload = state.chartCache[key];

    if (!payload || force) {
      try {
        const url = `/api/chart/${encodeURIComponent(symbol)}?range=${encodeURIComponent(range)}`;
        const res = await fetch(url, { cache: "no-store" });
        if (!res.ok) {
          console.error("Chart HTTP error:", res.status, url);
          return;
        }
        payload = await res.json();
        state.chartCache[key] = payload;
      } catch (err) {
        console.error("Chart fetch failed", err);
        return;
      }
    }

    if (symbol !== state.selectedSymbol || range !== state.chartRange) return;

    candleSeries.setData(payload.candles || []);
    volumeSeries.setData(payload.volume || []);
    sma20Series.setData(state.overlays.sma ? payload.sma20 || [] : []);
    sma50Series.setData(state.overlays.sma ? payload.sma50 || [] : []);
    bbUpperSeries.setData(state.overlays.bb ? payload.bb_upper || [] : []);
    bbLowerSeries.setData(state.overlays.bb ? payload.bb_lower || [] : []);
    rsiSeries.setData(payload.rsi || []);

    // Update S/R horizontal price lines
    srPriceLines.forEach((line) => {
      try {
        candleSeries.removePriceLine(line);
      } catch (_) {}
    });
    srPriceLines = [];

    const stock = getSelectedStock();
    if (state.overlays.sr && stock && stock.support_resistance) {
      const sr = stock.support_resistance;
      const levels = [
        { price: sr.r1, color: "rgba(239, 68, 68, 0.65)", title: "R1 壓力" },
        { price: sr.pivot, color: "rgba(56, 189, 248, 0.45)", title: "Pivot" },
        { price: sr.s1, color: "rgba(16, 185, 129, 0.65)", title: "S1 支撐" },
      ];
      levels.forEach((lv) => {
        if (lv.price !== null && lv.price !== undefined) {
          srPriceLines.push(
            candleSeries.createPriceLine({
              price: lv.price,
              color: lv.color,
              lineWidth: 1,
              lineStyle: LightweightCharts.LineStyle.Dashed,
              axisLabelVisible: true,
              title: lv.title,
            })
          );
        }
      });
    }

    priceChart.priceScale("right").applyOptions({ autoScale: true });
    priceChart.timeScale().fitContent();
    rsiChart.priceScale("right").applyOptions({ autoScale: true });
    rsiChart.timeScale().fitContent();
  }

  function getSelectedStock() {
    if (!state.data || !state.data.stocks) return null;
    return (
      state.data.stocks.find((s) => s.symbol === state.selectedSymbol) ||
      state.data.stocks[0] ||
      null
    );
  }

  function renderTopbar(d) {
    const sess = d.session || {};
    $("session-label").textContent = sess.label || "美股監控中";
    $("et-clock").textContent = sess.et_time || "";
    const dot = $("session-dot");
    dot.className = `status-dot ${sess.code || "closed"}`;

    const eng = d.engine || {};
    $("scan-count").textContent = eng.scan_count ?? 0;

    if (eng.scan_interval) {
      const sel = $("interval-select");
      if ([...sel.options].some((o) => Number(o.value) === eng.scan_interval)) {
        sel.value = String(eng.scan_interval);
      }
      $("cfg-interval").value = eng.scan_interval;
    }
    if (eng.price_alert_threshold) {
      $("cfg-threshold").value = eng.price_alert_threshold;
    }

    if (eng.last_scan_at) {
      const t = new Date(eng.last_scan_at);
      $("last-updated-text").textContent = `最後更新 ${t.toLocaleTimeString("zh-TW")}（耗時 ${eng.last_scan_duration_ms || 0}ms）`;
      state.nextScanAt = t.getTime() + (eng.scan_interval || 30) * 1000;
    }
  }

  function renderPulseStrip(d) {
    const sum = d.summary || {};
    $("summary-breadth").innerHTML = `<span class="up">${sum.bullish_count || 0} 多</span> / <span class="down">${sum.bearish_count || 0} 空</span>`;
    const sentEl = $("summary-sentiment");
    sentEl.textContent = `${sum.market_sentiment_label || "中性"} (${sum.market_sentiment_score ?? 0})`;
    sentEl.className = `summary-value ${sum.market_sentiment_score >= 15 ? "up" : sum.market_sentiment_score <= -15 ? "down" : ""}`;
    $("summary-alerts").textContent = (d.alerts || []).length;

    const tape = $("ticker-tape");
    tape.innerHTML = (d.stocks || [])
      .map((s) => {
        const isUp = (s.change_pct || 0) >= 0;
        const active = s.symbol === state.selectedSymbol ? "active" : "";
        return `
          <div class="tape-card ${active}" data-symbol="${s.symbol}">
            <div class="tape-info">
              <span class="tape-sym">${s.symbol}</span>
              <span class="tape-price mono">${fmtNum(s.price, 2, "$")}</span>
            </div>
            ${buildSparklineSvg(s.sparkline, isUp)}
            <span class="tape-pct mono ${dirClass(s.change_pct)}">${fmtSignedPct(s.change_pct)}</span>
          </div>
        `;
      })
      .join("");

    tape.querySelectorAll(".tape-card").forEach((el) => {
      el.addEventListener("click", () => selectSymbol(el.dataset.symbol));
    });
  }

  function renderWatchlistTable(d) {
    const tbody = $("watchlist-body");
    const stocks = d.stocks || [];
    if (!stocks.length) {
      tbody.innerHTML = `<tr><td colspan="10" class="loading-cell">正在向市場抓取即時報價與技術指標...</td></tr>`;
      return;
    }

    tbody.innerHTML = stocks
      .map((s) => {
        const tech = s.technical || {};
        const sr = s.support_resistance || {};
        const sent = s.sentiment || {};
        const selected = s.symbol === state.selectedSymbol ? "selected" : "";
        const rsiClass = tech.rsi14 >= 70 ? "down" : tech.rsi14 <= 30 ? "up" : "";
        return `
          <tr class="${selected}" data-symbol="${s.symbol}">
            <td>
              <div class="sym-cell">
                <span class="sym-ticker">${s.symbol}</span>
                <span class="sym-name">${s.name || s.symbol}</span>
              </div>
            </td>
            <td class="num mono">${fmtNum(s.price, 2, "$")}</td>
            <td class="num mono ${dirClass(s.change_pct)}">${fmtSignedPct(s.change_pct)}</td>
            <td><span class="signal-badge ${tech.signal_code || "neutral"}">${tech.signal || "中性"} · ${tech.score ?? 50}</span></td>
            <td class="num mono ${rsiClass}">${fmtNum(tech.rsi14, 1)}</td>
            <td>${tech.macd_state || "--"}</td>
            <td class="num mono">${fmtNum(tech.volume_ratio, 2, "", "x")}</td>
            <td>${sr.status || "--"}</td>
            <td><span class="signal-badge ${sent.code || "neutral"}">${sent.label || "中性"}</span></td>
            <td class="num">
              <button type="button" class="remove-btn" data-remove="${s.symbol}" title="移除 ${s.symbol}">✕</button>
            </td>
          </tr>
        `;
      })
      .join("");

    tbody.querySelectorAll("tr[data-symbol]").forEach((row) => {
      row.addEventListener("click", (e) => {
        if (e.target.closest("[data-remove]")) return;
        selectSymbol(row.dataset.symbol);
      });
    });

    tbody.querySelectorAll("[data-remove]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        await removeSymbol(btn.dataset.remove);
      });
    });
  }

  function renderDeepDive(stock) {
    if (!stock) return;
    const tech = stock.technical || {};
    const sr = stock.support_resistance || {};
    const fund = stock.fundamentals || {};
    const ret = stock.returns || {};

    $("detail-symbol").textContent = stock.symbol;
    $("detail-name").textContent = stock.name || stock.symbol;

    const sigEl = $("detail-signal");
    sigEl.textContent = `${tech.signal || "中性"} (${tech.score ?? 50}/100)`;
    sigEl.className = `signal-badge ${tech.signal_code || "neutral"}`;

    $("detail-price").textContent = fmtNum(stock.price, 2, "$");
    const chgEl = $("detail-change");
    chgEl.textContent = `${stock.change >= 0 ? "+" : ""}${fmtNum(stock.change, 2)} (${fmtSignedPct(stock.change_pct)})`;
    chgEl.className = `deep-change mono ${dirClass(stock.change_pct)}`;

    $("detail-day-range").textContent = `日區間 ${fmtNum(stock.day_low, 2, "$")} – ${fmtNum(stock.day_high, 2, "$")}`;
    $("rsi-chart-readout").textContent = `目前 ${fmtNum(tech.rsi14, 1)} (${tech.rsi_state || "中性"})`;
    $("detail-tech-score").textContent = `綜合評分 ${tech.score ?? 50}/100`;

    $("detail-tech-kv").innerHTML = `
      <div class="kv-item"><span class="kv-label">SMA 20</span><span class="kv-val mono">${fmtNum(tech.sma20, 2, "$")}</span></div>
      <div class="kv-item"><span class="kv-label">SMA 50</span><span class="kv-val mono">${fmtNum(tech.sma50, 2, "$")}</span></div>
      <div class="kv-item"><span class="kv-label">RSI (14)</span><span class="kv-val mono">${fmtNum(tech.rsi14, 1)}</span></div>
      <div class="kv-item"><span class="kv-label">MACD 柱狀</span><span class="kv-val mono ${dirClass(tech.macd_hist)}">${fmtNum(tech.macd_hist, 3)}</span></div>
      <div class="kv-item"><span class="kv-label">布林位置</span><span class="kv-val">${tech.bb_state || "--"}</span></div>
      <div class="kv-item"><span class="kv-label">成交量比</span><span class="kv-val mono">${fmtNum(tech.volume_ratio, 2, "", "x")} (${tech.volume_state || ""})</span></div>
    `;

    $("detail-reasons").innerHTML = (tech.reasons || ["技術結構處於中性平衡區間。"])
      .map((r) => `<li>${r}</li>`)
      .join("");

    $("detail-sr-status").textContent = sr.status || "--";
    const price = stock.price || 0;
    const distStr = (lv) => {
      if (!lv || !price) return "--";
      const pct = ((lv - price) / price) * 100;
      return `${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%`;
    };

    $("detail-sr-ladder").innerHTML = `
      <div class="sr-row"><span class="sr-tag res">R2 強壓力</span><span class="mono">${fmtNum(sr.r2, 2, "$")}</span><span class="sr-dist mono">${distStr(sr.r2)}</span></div>
      <div class="sr-row"><span class="sr-tag res">R1 壓力位</span><span class="mono">${fmtNum(sr.r1, 2, "$")}</span><span class="sr-dist mono">${distStr(sr.r1)}</span></div>
      <div class="sr-row current"><span class="sr-tag piv">目前現價</span><span class="mono">${fmtNum(price, 2, "$")}</span><span class="sr-dist mono">Pivot ${fmtNum(sr.pivot, 2, "$")}</span></div>
      <div class="sr-row"><span class="sr-tag sup">S1 支撐位</span><span class="mono">${fmtNum(sr.s1, 2, "$")}</span><span class="sr-dist mono">${distStr(sr.s1)}</span></div>
      <div class="sr-row"><span class="sr-tag sup">S2 強支撐</span><span class="mono">${fmtNum(sr.s2, 2, "$")}</span><span class="sr-dist mono">${distStr(sr.s2)}</span></div>
    `;

    $("detail-sector").textContent = [fund.sector, fund.industry].filter(Boolean).join(" · ") || "美股標的";
    $("detail-fundamentals").innerHTML = `
      <div class="kv-item"><span class="kv-label">總市值</span><span class="kv-val mono">${fmtMarketCap(fund.market_cap)}</span></div>
      <div class="kv-item"><span class="kv-label">本益比 (TTM)</span><span class="kv-val mono">${fmtNum(fund.pe_ttm, 1)}</span></div>
      <div class="kv-item"><span class="kv-label">預估本益比</span><span class="kv-val mono">${fmtNum(fund.pe_forward, 1)}</span></div>
      <div class="kv-item"><span class="kv-label">EPS / Beta</span><span class="kv-val mono">${fmtNum(fund.eps_ttm, 2)} / ${fmtNum(fund.beta, 2)}</span></div>
      <div class="kv-item"><span class="kv-label">近 5 日表現</span><span class="kv-val mono ${dirClass(ret.d5)}">${fmtSignedPct(ret.d5)}</span></div>
      <div class="kv-item"><span class="kv-label">近 1 月表現</span><span class="kv-val mono ${dirClass(ret.m1)}">${fmtSignedPct(ret.m1)}</span></div>
      <div class="kv-item"><span class="kv-label">近 3 月表現</span><span class="kv-val mono ${dirClass(ret.m3)}">${fmtSignedPct(ret.m3)}</span></div>
      <div class="kv-item"><span class="kv-label">分析師目標價</span><span class="kv-val mono">${fmtNum(fund.target_mean, 2, "$")}</span></div>
    `;

    const w52Wrap = $("detail-week52-wrap");
    if (fund.week52_low && fund.week52_high) {
      const pos = fund.week52_pos_pct ?? 50;
      w52Wrap.innerHTML = `
        <div class="week52-header">
          <span>52 週區間位置</span>
          <span class="mono">${fmtNum(fund.week52_low, 2, "$")} — ${fmtNum(fund.week52_high, 2, "$")}（目前位於 ${pos.toFixed(0)}%）</span>
        </div>
        <div class="week52-track">
          <div class="week52-fill" style="width:${pos}%"></div>
          <div class="week52-thumb" style="left:${pos}%"></div>
        </div>
      `;
    } else {
      w52Wrap.innerHTML = "";
    }
  }

  function renderAlerts(d) {
    const container = $("alerts-feed");
    let items = d.alerts || [];
    if (state.alertFilter === "high") {
      items = items.filter((a) => a.severity === "high");
    } else if (state.alertFilter === "selected" && state.selectedSymbol) {
      items = items.filter((a) => a.symbol === state.selectedSymbol);
    }

    if (!items.length) {
      container.innerHTML = `<div class="empty-state">目前沒有符合篩選條件的即時異動預警。</div>`;
      return;
    }

    container.innerHTML = items
      .map(
        (a) => `
        <div class="alert-item" data-symbol="${a.symbol}">
          <div class="alert-top">
            <span class="alert-type ${a.severity || "info"}">${a.type}</span>
            <span class="alert-time mono">${fmtTimeAgo(a.timestamp)}</span>
          </div>
          <div class="alert-title">${a.title}</div>
          <div class="alert-detail">${a.detail}</div>
        </div>
      `
      )
      .join("");

    container.querySelectorAll(".alert-item").forEach((el) => {
      el.addEventListener("click", () => selectSymbol(el.dataset.symbol));
    });
  }

  function renderNews(d) {
    const container = $("news-feed");
    let items = d.news || [];
    if (state.newsFilter === "selected" && state.selectedSymbol) {
      items = items.filter((n) => n.symbol === state.selectedSymbol);
    }

    if (!items.length) {
      container.innerHTML = `<div class="empty-state">暫無相關即時新聞。</div>`;
      return;
    }

    container.innerHTML = items
      .map((n) => {
        const sent = n.sentiment || { code: "neutral", label: "中性" };
        const href = n.link || "#";
        return `
          <a class="news-item" href="${href}" target="_blank" rel="noopener noreferrer">
            <div class="news-meta">
              <div class="news-meta-left">
                <span class="news-sym mono">${n.symbol}</span>
                <span>${n.publisher || "Yahoo Finance"}</span>
                <span>· ${fmtTimeAgo(n.published_at)}</span>
              </div>
              <span class="signal-badge ${sent.code}">${sent.label}</span>
            </div>
            <div class="news-title">${n.title}</div>
            ${n.summary ? `<div class="news-summary">${n.summary}</div>` : ""}
          </a>
        `;
      })
      .join("");
  }

  function fmtUsdCompact(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
    const n = Number(v);
    const abs = Math.abs(n);
    const sign = n < 0 ? "-" : "";
    if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`;
    if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(2)}M`;
    if (abs >= 1e3) return `${sign}$${(abs / 1e3).toFixed(1)}K`;
    return `${sign}$${abs.toFixed(0)}`;
  }

  function fmtShares(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
    return Number(v).toLocaleString("en-US");
  }

  function renderSmartMoneyData(sm) {
    const summaryEl = $("sm-summary-grid");
    const wrapEl = $("sm-table-wrap");
    const linkEl = $("sm-edgar-link");

    if (!sm) {
      summaryEl.innerHTML = "";
      wrapEl.innerHTML = `<div class="empty-state">正在向 SEC 與機構資料庫抓取 Form 4 / 13F 明細...</div>`;
      return;
    }

    if (state.smartMoneyTab === "form4") {
      linkEl.href = sm.sec_form4_url || "https://www.sec.gov/edgar/searchedgar/companysearch";
      linkEl.textContent = "SEC Form 4 原檔 ↗";
      const f4 = sm.form4 || {};
      const sum = f4.summary || {};
      const txs = f4.transactions || [];

      summaryEl.innerHTML = `
        <div class="kv-item"><span class="kv-label">90 日內部人訊號</span><span class="kv-val"><span class="signal-badge ${sum.signal_code || "neutral"}">${sum.signal || "無顯著異動"}</span></span></div>
        <div class="kv-item"><span class="kv-label">近 90 日買進 / 賣出</span><span class="kv-val mono"><span class="up">${sum.buy_count_90d ?? 0} 買</span> / <span class="down">${sum.sell_count_90d ?? 0} 賣</span></span></div>
        <div class="kv-item"><span class="kv-label">90 日買進金額</span><span class="kv-val mono up">${fmtUsdCompact(sum.buy_value_90d)}</span></div>
        <div class="kv-item"><span class="kv-label">90 日賣出金額</span><span class="kv-val mono down">${fmtUsdCompact(sum.sell_value_90d)}</span></div>
      `;

      if (!txs.length) {
        wrapEl.innerHTML = `<div class="empty-state">${sm.symbol} 近期無 SEC Form 4 內部人交易申報（ETF 通常無內部人申報）。</div>`;
        return;
      }

      wrapEl.innerHTML = `
        <table class="sm-table">
          <thead>
            <tr>
              <th>申報日期</th>
              <th>內部人 / 職稱</th>
              <th>交易類型</th>
              <th class="num">股數</th>
              <th class="num">預估金額</th>
              <th>備註</th>
            </tr>
          </thead>
          <tbody>
            ${txs
              .map((tx) => {
                const badgeCls = tx.action_code === "buy" ? "bullish" : tx.action_code === "sell" ? "bearish" : "neutral";
                return `
                  <tr>
                    <td class="mono">${tx.date || "--"}</td>
                    <td>
                      <div class="sm-person">
                        <span class="sm-person-name">${tx.insider || "--"}</span>
                        ${tx.position ? `<span class="sm-person-role">${tx.position}</span>` : ""}
                      </div>
                    </td>
                    <td><span class="signal-badge ${badgeCls}">${tx.action || "異動"}</span></td>
                    <td class="num mono">${fmtShares(tx.shares)}</td>
                    <td class="num mono">${tx.value ? fmtUsdCompact(tx.value) : "--"}</td>
                    <td><div class="sm-note" title="${(tx.text || "").replace(/"/g, "&quot;")}">${tx.text || "--"}</div></td>
                  </tr>
                `;
              })
              .join("")}
          </tbody>
        </table>
      `;
    } else {
      linkEl.href = sm.sec_13f_url || "https://www.sec.gov/edgar/searchedgar/companysearch";
      linkEl.textContent = "SEC 13F 原檔 ↗";
      const h13 = sm.holdings_13f || {};
      const sum = h13.summary || {};
      const holders = h13.holders || [];

      summaryEl.innerHTML = `
        <div class="kv-item"><span class="kv-label">13F 機構動向</span><span class="kv-val"><span class="signal-badge ${sum.signal_code || "neutral"}">${sum.signal || "持倉穩定"}</span></span></div>
        <div class="kv-item"><span class="kv-label">總機構持股 / 前十大</span><span class="kv-val mono">${fmtNum(sum.inst_ownership_pct, 1, "", "%")} / ${fmtNum(sum.top10_pct, 1, "", "%")}</span></div>
        <div class="kv-item"><span class="kv-label">前十大加碼 / 減碼</span><span class="kv-val mono"><span class="up">${sum.increased_count ?? 0} 加</span> / <span class="down">${sum.decreased_count ?? 0} 減</span></span></div>
        <div class="kv-item"><span class="kv-label">最新 13F 報告季</span><span class="kv-val mono">${sum.latest_report_date || "--"}</span></div>
      `;

      if (!holders.length) {
        wrapEl.innerHTML = `<div class="empty-state">${sm.symbol} 暫無前十大 13F 機構持倉明細。</div>`;
        return;
      }

      wrapEl.innerHTML = `
        <table class="sm-table">
          <thead>
            <tr>
              <th>機構名稱（13F 申報人）</th>
              <th class="num">持股比例</th>
              <th class="num">持有股數</th>
              <th class="num">持倉市值</th>
              <th class="num">單季變動</th>
              <th class="num">申報日期</th>
            </tr>
          </thead>
          <tbody>
            ${holders
              .map((h) => {
                const chgCls = dirClass(h.pct_change);
                return `
                  <tr>
                    <td><span class="sm-person-name">${h.holder}</span></td>
                    <td class="num mono">${fmtNum(h.pct_held, 2, "", "%")}</td>
                    <td class="num mono">${fmtShares(h.shares)}</td>
                    <td class="num mono">${fmtUsdCompact(h.value)}</td>
                    <td class="num mono ${chgCls}">${fmtSignedPct(h.pct_change)}</td>
                    <td class="num mono">${h.date_reported || "--"}</td>
                  </tr>
                `;
              })
              .join("")}
          </tbody>
        </table>
      `;
    }
  }

  async function ensureSmartMoney(stock) {
    if (!stock) return;
    const sym = stock.symbol;
    const sm = stock.smart_money || state.smartMoneyCache[sym];
    if (sm) {
      state.smartMoneyCache[sym] = sm;
      renderSmartMoneyData(sm);
      return;
    }
    renderSmartMoneyData(null);
    try {
      const res = await fetch(`/api/smart-money/${encodeURIComponent(sym)}`, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      state.smartMoneyCache[sym] = data;
      if (state.selectedSymbol === sym) {
        renderSmartMoneyData(data);
      }
    } catch (err) {
      console.error("Smart money fetch failed", err);
    }
  }

  function renderSmartMoneyFeed(d) {
    const container = $("smart-money-feed");
    const items = d.smart_money_feed || [];
    if (!items.length) {
      container.innerHTML = `<div class="empty-state">背景正在同步追蹤清單的 SEC Form 4 申報紀錄...</div>`;
      return;
    }

    container.innerHTML = items
      .slice(0, 12)
      .map((tx) => {
        const badgeCls = tx.action_code === "buy" ? "bullish" : "bearish";
        return `
          <div class="sm-feed-item" data-symbol="${tx.symbol}">
            <div class="sm-feed-top">
              <div class="sm-feed-meta">
                <span class="news-sym mono">${tx.symbol}</span>
                <span class="signal-badge ${badgeCls}">${tx.action}</span>
                <span class="mono">${tx.value ? fmtUsdCompact(tx.value) : fmtShares(tx.shares) + " 股"}</span>
              </div>
              <span class="alert-time mono">${tx.date || ""}</span>
            </div>
            <div class="alert-title">${tx.insider}${tx.position ? ` · ${tx.position}` : ""}</div>
            ${tx.text ? `<div class="alert-detail">${tx.text}</div>` : ""}
          </div>
        `;
      })
      .join("");

    container.querySelectorAll(".sm-feed-item").forEach((el) => {
      el.addEventListener("click", () => {
        state.smartMoneyTab = "form4";
        $("sm-tabs").querySelectorAll("button").forEach((b) => {
          b.classList.toggle("active", b.dataset.smTab === "form4");
        });
        selectSymbol(el.dataset.symbol);
      });
    });
  }

  function renderAll(d, refreshChart = false) {
    state.data = d;
    if (!state.selectedSymbol && d.stocks && d.stocks.length) {
      state.selectedSymbol = d.stocks[0].symbol;
      refreshChart = true;
    } else if (
      state.selectedSymbol &&
      d.stocks &&
      d.stocks.length &&
      !d.stocks.some((s) => s.symbol === state.selectedSymbol)
    ) {
      state.selectedSymbol = d.stocks[0].symbol;
      refreshChart = true;
    }

    renderTopbar(d);
    renderPulseStrip(d);
    renderWatchlistTable(d);
    const selected = getSelectedStock();
    renderDeepDive(selected);
    ensureSmartMoney(selected);
    renderAlerts(d);
    renderSmartMoneyFeed(d);
    renderNews(d);

    if (selected && refreshChart) {
      loadChart(selected.symbol, state.chartRange, true);
    }
  }

  function selectSymbol(symbol) {
    if (!symbol) return;
    state.selectedSymbol = symbol;
    if (state.data) {
      renderPulseStrip(state.data);
      renderWatchlistTable(state.data);
      const selected = getSelectedStock();
      renderDeepDive(selected);
      ensureSmartMoney(selected);
      renderAlerts(state.data);
      renderNews(state.data);
      loadChart(symbol, state.chartRange, false);
    }
  }

  function showFeedback(msg, type = "") {
    const el = $("add-symbol-feedback");
    el.textContent = msg;
    el.className = `inline-feedback ${type}`;
    if (msg) {
      setTimeout(() => {
        if (el.textContent === msg) {
          el.textContent = "";
          el.className = "inline-feedback";
        }
      }, 4500);
    }
  }

  async function addSymbol(symbol) {
    const sym = symbol.trim().toUpperCase();
    if (!sym) return;
    const btn = $("add-symbol-btn");
    btn.disabled = true;
    btn.textContent = "查詢中...";
    try {
      const res = await fetch("/api/watchlist", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol: sym }),
      });
      const body = await res.json();
      if (!res.ok) {
        showFeedback(body.detail || "無法新增該代號", "error");
        return;
      }
      $("add-symbol-input").value = "";
      showFeedback(`已將 ${sym} 加入即時持續追蹤清單。`, "success");
      state.selectedSymbol = sym;
      const stateRes = await fetch("/api/state");
      if (stateRes.ok) renderAll(await stateRes.json(), true);
    } catch (err) {
      showFeedback("網路請求失敗，請稍後再試。", "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "加入追蹤";
    }
  }

  async function removeSymbol(symbol) {
    try {
      const res = await fetch(`/api/watchlist/${encodeURIComponent(symbol)}`, {
        method: "DELETE",
      });
      if (!res.ok) {
        const body = await res.json();
        showFeedback(body.detail || "無法移除標的", "error");
      }
    } catch (err) {
      console.error("Delete symbol error", err);
    }
  }

  function connectSSE() {
    const statusEl = $("sse-status");
    const es = new EventSource("/api/stream");

    es.onopen = () => {
      statusEl.textContent = "即時串流中";
      statusEl.className = "meta-val up";
    };

    es.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data);
        const isFirst = !state.data || !(state.data.stocks && state.data.stocks.length);
        renderAll(payload, isFirst);
      } catch (err) {
        console.error("SSE parse error", err);
      }
    };

    es.onerror = () => {
      statusEl.textContent = "重新連線中...";
      statusEl.className = "meta-val down";
    };
  }

  function bindEvents() {
    $("add-symbol-form").addEventListener("submit", (e) => {
      e.preventDefault();
      addSymbol($("add-symbol-input").value);
    });

    $("refresh-btn").addEventListener("click", async () => {
      const btn = $("refresh-btn");
      btn.disabled = true;
      btn.textContent = "掃描中...";
      try {
        await fetch("/api/refresh", { method: "POST" });
        if (state.selectedSymbol) {
          await loadChart(state.selectedSymbol, state.chartRange, true);
        }
      } finally {
        setTimeout(() => {
          btn.disabled = false;
          btn.textContent = "立即掃描";
        }, 1200);
      }
    });

    $("interval-select").addEventListener("change", async (e) => {
      const scan_interval = Number(e.target.value);
      await fetch("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scan_interval }),
      });
    });

    $("range-switcher").querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("range-switcher").querySelectorAll("button").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.chartRange = btn.dataset.range;
        if (state.selectedSymbol) loadChart(state.selectedSymbol, state.chartRange, false);
      });
    });

    ["sma", "bb", "sr"].forEach((key) => {
      $(`toggle-${key}`).addEventListener("change", (e) => {
        state.overlays[key] = e.target.checked;
        if (state.selectedSymbol) loadChart(state.selectedSymbol, state.chartRange, false);
      });
    });

    $("alert-filter").querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("alert-filter").querySelectorAll("button").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.alertFilter = btn.dataset.filter;
        if (state.data) renderAlerts(state.data);
      });
    });

    $("news-filter").querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("news-filter").querySelectorAll("button").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.newsFilter = btn.dataset.filter;
        if (state.data) renderNews(state.data);
      });
    });

    $("sm-tabs").querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("sm-tabs").querySelectorAll("button").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.smartMoneyTab = btn.dataset.smTab;
        const selected = getSelectedStock();
        if (selected) ensureSmartMoney(selected);
      });
    });

    // Main view navigation (Autopilot HQ vs Terminal)
    ["nav-autopilot-btn", "nav-terminal-btn"].forEach((id) => {
      $(id).addEventListener("click", () => switchMainView($(id).dataset.view));
    });

    // Autopilot Sub-tabs
    $("ap-subtabs").querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.apTab = btn.dataset.apTab;
        $("ap-subtabs").querySelectorAll("button").forEach((b) => {
          b.classList.toggle("active", b.dataset.apTab === state.apTab);
        });
        ["portfolios", "news", "audit"].forEach((t) => {
          $(`ap-panel-${t}`).classList.toggle("hidden", t !== state.apTab);
        });
      });
    });

    // Autopilot manual tick / cloud refresh button
    $("ap-tick-btn").addEventListener("click", async () => {
      const btn = $("ap-tick-btn");
      const fb = $("ap-tick-feedback");
      btn.disabled = true;
      btn.textContent = IS_STATIC_PAGES ? "同步雲端最新數據..." : "掃描新聞與決策中...";
      try {
        if (IS_STATIC_PAGES) {
          await loadAutopilot(true);
          fb.textContent = "已同步 GitHub 24/7 雲端引擎最新持倉、新聞閱讀與買賣決定！";
          fb.className = "inline-feedback success";
        } else {
          const res = await fetch("/api/autopilot/tick", { method: "POST" });
          const data = await res.json();
          if (res.ok && data.ok) {
            fb.textContent = `已完成第 ${data.cycle_count} 輪掃描：新閱讀 ${data.fresh_news} 篇新聞、執行 ${data.new_actions} 筆買賣調整（耗時 ${data.duration_ms}ms）。`;
            fb.className = "inline-feedback success";
            await loadAutopilot(true);
          } else {
            fb.textContent = "本輪掃描暫無可用更新，系統將自動重試。";
            fb.className = "inline-feedback error";
          }
        }
      } finally {
        btn.disabled = false;
        btn.textContent = IS_STATIC_PAGES ? "刷新最新數據" : "立即掃描決策";
      }
    });

    // Autopilot portfolio sorting
    $("ap-sort-controls").querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("ap-sort-controls").querySelectorAll("button").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.apSort = btn.dataset.sort;
        if (state.autopilotData) renderAutopilot(state.autopilotData);
      });
    });

    // Autopilot action filters
    $("ap-action-filter").querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("ap-action-filter").querySelectorAll("button").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.apActionFilter = btn.dataset.afilter;
        if (state.autopilotData) renderAutopilotActions(state.autopilotData);
      });
    });

    // Autopilot news filters
    $("ap-news-filter").querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("ap-news-filter").querySelectorAll("button").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.apNewsFilter = btn.dataset.nfilter;
        if (state.autopilotData) renderAutopilotNews(state.autopilotData);
      });
    });

    // Load selected strategy holdings into live Terminal watchlist
    $("apd-load-terminal-btn").addEventListener("click", async () => {
      if (!state.selectedPortfolioId) return;
      const btn = $("apd-load-terminal-btn");
      btn.disabled = true;
      btn.textContent = "載入中...";
      try {
        const res = await fetch(`/api/strategies/${encodeURIComponent(state.selectedPortfolioId)}/activate`, {
          method: "POST",
        });
        if (res.ok) {
          const data = await res.json();
          switchMainView("terminal");
          showFeedback(`已將「${data.name}」成分股載入即時盯盤清單。`, "success");
          const stRes = await fetch("/api/state", { cache: "no-store" });
          if (stRes.ok) renderAll(await stRes.json(), true);
        }
      } finally {
        btn.disabled = false;
        btn.textContent = "在終端盯盤此組合";
      }
    });

    // 2-Week Audit review submission
    $("ap-review-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = $("ap-save-review-btn");
      const fb = $("ap-review-feedback");
      btn.disabled = true;
      btn.textContent = "存檔中...";
      try {
        const note = $("ap-review-note").value.trim();
        const res = await fetch("/api/autopilot/review", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ note }),
        });
        if (res.ok) {
          $("ap-review-note").value = "";
          fb.textContent = "已永久儲存本次雙週檢討報告，並將下一次 14 天檢討日往後推移 2 星期！";
          fb.className = "inline-feedback success";
          await loadAutopilot(true);
        } else {
          fb.textContent = "儲存失敗，請稍後再試。";
          fb.className = "inline-feedback error";
        }
      } finally {
        btn.disabled = false;
        btn.textContent = "儲存本次雙週檢討並開啟下個 14 天週期";
      }
    });

    // Settings modal
    const modal = $("settings-modal");
    const closeModal = () => modal.classList.add("hidden");
    $("settings-btn").addEventListener("click", () => modal.classList.remove("hidden"));
    $("close-modal-btn").addEventListener("click", closeModal);
    $("cancel-modal-btn").addEventListener("click", closeModal);
    modal.addEventListener("click", (e) => {
      if (e.target === modal) closeModal();
    });

    $("settings-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const body = {
        scan_interval: Number($("cfg-interval").value),
        price_alert_threshold: Number($("cfg-threshold").value),
        webhook_url: $("cfg-webhook").value.trim(),
      };
      await fetch("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      closeModal();
      const fb = $("ap-tick-feedback");
      fb.textContent = "已更新推播 Webhook 與預警設定。";
      fb.className = "inline-feedback success";
    });
  }

  function switchMainView(view) {
    state.activeView = view;
    const isAp = view === "autopilot";
    $("view-autopilot").classList.toggle("hidden", !isAp);
    $("view-terminal").classList.toggle("hidden", isAp);
    $("nav-autopilot-btn").classList.toggle("active", isAp);
    $("nav-terminal-btn").classList.toggle("active", !isAp);

    if (isAp) {
      loadAutopilot(false);
    } else {
      // Ensure charts measure container width cleanly when unhidden
      setTimeout(() => {
        const pc = $("price-chart");
        const rc = $("rsi-chart");
        if (priceChart && pc && pc.clientWidth > 0) {
          priceChart.applyOptions({ width: pc.clientWidth });
        }
        if (rsiChart && rc && rc.clientWidth > 0) {
          rsiChart.applyOptions({ width: rc.clientWidth });
        }
        if (state.selectedSymbol) {
          loadChart(state.selectedSymbol, state.chartRange, false);
        }
      }, 40);
    }
  }

  async function loadAutopilot(force = false) {
    if (state.autopilotData && !force) {
      renderAutopilot(state.autopilotData);
      return;
    }
    try {
      const url = IS_STATIC_PAGES
        ? `./data/autopilot.json?t=${Date.now()}`
        : "/api/autopilot";
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) return;
      const payload = await res.json();
      state.autopilotData = payload;
      renderAutopilot(payload);
    } catch (err) {
      console.error("Failed loading autopilot", err);
    }
  }

  function fmtMoney(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
    const n = Number(v);
    const sign = n < 0 ? "-" : "";
    return `${sign}$${Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }

  function renderAutopilot(d) {
    const st = d.status || {};
    const rev = d.review_schedule || {};
    const ov = d.overview || {};
    const aud = d.audit || {};

    if (st.session) {
      $("session-label").textContent = st.session.label || "美股監控中";
      $("et-clock").textContent = st.session.et_time || "";
      $("session-dot").className = `status-dot ${st.session.code || "closed"}`;
    }

    // Topbar & Hero
    $("ap-top-news-count").textContent = `${st.news_read_total ?? 0} 篇`;
    $("ap-top-action-count").textContent = `${st.total_actions ?? 0} 筆`;
    $("ap-news-tab-badge").textContent = (d.news_log || []).length;
    $("ap-start-date").textContent = st.start_date || "--";
    $("ap-cycle-count").textContent = st.cycle_count ?? 0;
    $("ap-storage-label").textContent = st.storage || "";

    if (st.last_cycle_at) {
      const t = new Date(st.last_cycle_at);
      $("ap-last-cycle-text").textContent = IS_STATIC_PAGES
        ? `最新雲端自主掃描 ${t.toLocaleString("zh-TW", { hour12: false })}（GitHub Actions 24/7 自動巡航）`
        : `最新自主掃描 ${t.toLocaleTimeString("zh-TW")}（每 ${Math.round((st.interval_sec || 180) / 60)} 分鐘自動巡航）`;
    }

    // 2-week reminder card + Google Calendar deep link
    const dueDate = rev.review_due_date || "2026-12-22";
    $("ap-due-date").textContent = dueDate;
    $("ap-countdown-text").textContent = rev.is_review_due
      ? "⏰ 2 星期檢討時間已到！請進入檢討報告"
      : `距離檢討日尚餘 ${rev.days_left ?? 14} 天 ${rev.hours_left ?? 0} 小時`;

    const gcalDate = dueDate.replace(/-/g, "");
    const pageUrl = st.public_url || window.location.href.split("#")[0].split("?")[0];
    const gcalTitle = encodeURIComponent("Stock Pulse 雙週 AI 操盤檢討（檢視 10 套方案與 Action 好壞）");
    const gcalDetails = encodeURIComponent(
      `2 星期檢討時間到！一鍵進入 Stock Pulse 查看 10 套 AI 自主持倉與過去 14 天所有 BUY/SELL 決策審計報告：\n${pageUrl}`
    );
    $("ap-gcal-link").href = `https://calendar.google.com/calendar/render?action=TEMPLATE&text=${gcalTitle}&dates=${gcalDate}/${gcalDate}&details=${gcalDetails}`;

    // 4 Overview KPIs
    $("ap-total-equity").textContent = fmtMoney(ov.total_equity);
    const pnlSign = (ov.total_pnl || 0) >= 0 ? "+" : "";
    $("ap-total-pnl").innerHTML = `累計損益 <span class="${dirClass(ov.total_pnl)}">${pnlSign}${fmtMoney(ov.total_pnl)} (${fmtSignedPct(ov.total_return_pct)})</span>`;

    $("ap-bench-spy").innerHTML = `SPY <span class="${dirClass(ov.spy_return_pct)}">${fmtSignedPct(ov.spy_return_pct)}</span>`;
    $("ap-bench-qqq").innerHTML = `QQQ <span class="${dirClass(ov.qqq_return_pct)}">${fmtSignedPct(ov.qqq_return_pct)}</span>`;

    if (ov.leader) {
      $("ap-leader-text").innerHTML = `<span class="up">領先 ${ov.leader.id}</span> <span class="mono ${dirClass(ov.leader.return_pct)}">${fmtSignedPct(ov.leader.return_pct)}</span>`;
    }
    if (ov.laggard) {
      $("ap-laggard-text").innerHTML = `落後 ${ov.laggard.id} <span class="mono ${dirClass(ov.laggard.return_pct)}">${fmtSignedPct(ov.laggard.return_pct)}</span>`;
    }

    $("ap-win-rate").textContent = aud.win_rate_pct !== null && aud.win_rate_pct !== undefined ? `${aud.win_rate_pct}%` : "累積驗證中";
    $("ap-win-breakdown").innerHTML = `好決策 <span class="up">${aud.good_count ?? 0}</span> / 待檢討 <span class="down">${aud.bad_count ?? 0}</span>（共評核 ${aud.evaluated_count ?? 0} 筆）`;

    // 10 Portfolios Table
    const pfs = [...(d.portfolios || [])];
    pfs.sort((a, b) => {
      if (state.apSort === "return") return (b.total_return_pct ?? -999) - (a.total_return_pct ?? -999);
      if (state.apSort === "cagr_3y") return ((b.backtest || {}).cagr_3y ?? -999) - ((a.backtest || {}).cagr_3y ?? -999);
      if (state.apSort === "sharpe") return ((b.backtest || {}).sharpe ?? -999) - ((a.backtest || {}).sharpe ?? -999);
      if (state.apSort === "max_dd") return ((b.backtest || {}).max_dd ?? -999) - ((a.backtest || {}).max_dd ?? -999);
      return a.id.localeCompare(b.id);
    });

    const tbody = $("ap-portfolios-body");
    tbody.innerHTML = pfs
      .map((p) => {
        const bt = p.backtest || {};
        const selected = p.id === state.selectedPortfolioId ? "selected" : "";
        return `
          <tr class="${selected}" data-pid="${p.id}">
            <td>
              <div class="sym-cell">
                <span class="sym-ticker">${p.name}</span>
                <span class="sym-name" style="max-width:260px">${(p.positions || []).map((x) => x.symbol).join(" · ")}</span>
              </div>
            </td>
            <td><span class="signal-badge neutral">${p.style}</span></td>
            <td class="num mono">${fmtMoney(p.equity)}</td>
            <td class="num mono ${dirClass(p.total_return_pct)}">${fmtSignedPct(p.total_return_pct)}</td>
            <td class="num mono ${dirClass(p.alpha_vs_spy_pct)}">${fmtSignedPct(p.alpha_vs_spy_pct)}</td>
            <td class="num mono">${fmtNum(p.cash_pct, 1, "", "%")}</td>
            <td class="num mono">${p.action_count} 筆</td>
            <td class="num mono up">${bt.cagr_3y !== undefined ? fmtSignedPct(bt.cagr_3y) : "--"}</td>
            <td class="num mono down">${bt.max_dd !== undefined ? fmtNum(bt.max_dd, 1, "", "%") : "--"}</td>
          </tr>
        `;
      })
      .join("");

    tbody.querySelectorAll("tr[data-pid]").forEach((row) => {
      row.addEventListener("click", () => {
        state.selectedPortfolioId = row.dataset.pid;
        renderAutopilot(state.autopilotData);
      });
    });

    const activePf = pfs.find((p) => p.id === state.selectedPortfolioId) || pfs[0];
    if (activePf) renderPortfolioDetail(activePf);
    renderAutopilotActions(d);
    renderAutopilotNews(d);
    renderAutopilotAudit(d);
  }

  function renderPortfolioDetail(p) {
    const bt = p.backtest || {};
    $("apd-id-badge").textContent = `${p.id} · ${p.code}`;
    $("apd-style-badge").textContent = p.style;
    $("apd-risk-badge").textContent = p.risk_level;
    $("apd-target-badge").textContent = `目標年化 ${p.target_cagr}`;
    $("apd-title").textContent = p.name;
    $("apd-cash-summary").textContent = `戰術現金 ${fmtMoney(p.cash)} (${p.cash_pct}%) · 已實現損益 ${fmtMoney(p.realized_pnl)}`;

    $("apd-kpi-strip").innerHTML = `
      <div class="kv-item"><span class="kv-label">目前總淨值</span><span class="kv-val mono">${fmtMoney(p.equity)}</span></div>
      <div class="kv-item"><span class="kv-label">實盤累計報酬</span><span class="kv-val mono ${dirClass(p.total_return_pct)}">${fmtSignedPct(p.total_return_pct)}</span></div>
      <div class="kv-item"><span class="kv-label">Alpha vs SPY</span><span class="kv-val mono ${dirClass(p.alpha_vs_spy_pct)}">${fmtSignedPct(p.alpha_vs_spy_pct)}</span></div>
      <div class="kv-item"><span class="kv-label">未實現損益</span><span class="kv-val mono ${dirClass(p.unrealized_pnl)}">${fmtMoney(p.unrealized_pnl)}</span></div>
      <div class="kv-item"><span class="kv-label">3 年歷史 CAGR</span><span class="kv-val mono up">${bt.cagr_3y !== undefined ? fmtSignedPct(bt.cagr_3y) : "--"}</span></div>
      <div class="kv-item"><span class="kv-label">夏普 / 最大回撤</span><span class="kv-val mono">${bt.sharpe !== undefined ? fmtNum(bt.sharpe, 2) : "--"} / ${bt.max_dd !== undefined ? fmtNum(bt.max_dd, 1, "", "%") : "--"}</span></div>
    `;

    const hBody = $("apd-holdings-body");
    hBody.innerHTML = (p.positions || [])
      .map((pos) => {
        return `
          <tr>
            <td><button type="button" class="sym-jump-btn" data-jump-sym="${pos.symbol}">${pos.symbol}</button></td>
            <td class="num mono">${fmtNum(pos.weight_pct, 1, "", "%")}</td>
            <td class="num mono">${fmtNum(pos.shares, 2)}</td>
            <td class="num mono">${fmtNum(pos.avg_cost, 2, "$")}</td>
            <td class="num mono">${fmtNum(pos.current_price, 2, "$")}</td>
            <td class="num mono">${fmtMoney(pos.market_value)}</td>
            <td class="num mono ${dirClass(pos.unrealized_pnl)}">${fmtMoney(pos.unrealized_pnl)} (${fmtSignedPct(pos.unrealized_pnl_pct)})</td>
            <td>${pos.tech_signal ? `${pos.tech_signal} (${pos.tech_score ?? "--"})` : "--"}</td>
          </tr>
        `;
      })
      .join("");

    hBody.querySelectorAll("[data-jump-sym]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sym = btn.dataset.jumpSym;
        if (IS_STATIC_PAGES) {
          window.open(`https://finance.yahoo.com/quote/${encodeURIComponent(sym)}`, "_blank", "noopener,noreferrer");
          return;
        }
        switchMainView("terminal");
        if (state.data && state.data.stocks && state.data.stocks.some((st) => st.symbol === sym)) {
          selectSymbol(sym);
        } else {
          await addSymbol(sym);
        }
      });
    });

    $("apd-market-dir").textContent = p.market_direction || "";
    $("apd-logic").textContent = p.logic || "";
    $("apd-strengths").innerHTML = (p.strengths || []).map((t) => `<li>${t}</li>`).join("");
    $("apd-weaknesses").innerHTML = (p.weaknesses || []).map((t) => `<li>${t}</li>`).join("");
  }

  function renderAutopilotActions(d) {
    const container = $("ap-action-feed");
    let items = d.actions || [];
    if (state.apActionFilter === "dynamic") {
      items = items.filter((a) => a.trigger_type !== "初始建倉");
    } else if (state.apActionFilter === "BUY" || state.apActionFilter === "SELL") {
      items = items.filter((a) => a.side === state.apActionFilter);
    } else if (state.apActionFilter === "selected") {
      items = items.filter((a) => a.strategy_id === state.selectedPortfolioId);
    }

    if (!items.length) {
      container.innerHTML = `<div class="empty-state">目前篩選條件下尚無買賣決定紀錄（系統每 3 分鐘自動掃描新聞與價量，觸發條件將自動下單）。</div>`;
      return;
    }

    container.innerHTML = items
      .slice(0, 60)
      .map((a) => {
        const dt = new Date(a.timestamp).toLocaleString("zh-TW", { hour12: false });
        return `
          <div class="action-card">
            <div class="action-top">
              <div class="action-badges">
                <span class="side-pill ${a.side}">${a.side === "BUY" ? "買進 BUY" : "賣出 SELL"}</span>
                <span class="news-sym mono">${a.strategy_id} · ${a.symbol}</span>
                <span class="catalyst-chip">${a.trigger_type}</span>
              </div>
              <span class="verdict-pill ${a.verdict_code}">${a.verdict} (${fmtSignedPct(a.decision_edge_pct)})</span>
            </div>
            <div class="action-nums mono">
              ${fmtNum(a.shares, 2)} 股 @ $${fmtNum(a.price, 2)}（現價 $${fmtNum(a.current_price, 2)}）· 金額 ${fmtMoney(a.amount)}
            </div>
            <div class="action-reason">${a.reason}</div>
            ${a.news_headline ? `<div class="action-news-quote">觸發新聞：${a.news_headline}</div>` : ""}
            <div class="alert-time mono">${dt}</div>
          </div>
        `;
      })
      .join("");
  }

  function renderAutopilotNews(d) {
    const container = $("ap-news-grid");
    let items = d.news_log || [];
    if (state.apNewsFilter === "bullish") {
      items = items.filter((n) => n.impact_code === "bullish");
    } else if (state.apNewsFilter === "bearish") {
      items = items.filter((n) => n.impact_code === "bearish");
    } else if (state.apNewsFilter === "triggered") {
      items = items.filter((n) => Boolean(n.triggered_action));
    }

    if (!items.length) {
      container.innerHTML = `<div class="empty-state" style="grid-column:1/-1">目前篩選條件下暫無新聞紀錄。</div>`;
      return;
    }

    container.innerHTML = items
      .map((n) => {
        const cats = (n.catalysts || []).map((c) => `<span class="catalyst-chip">${c}</span>`).join("");
        const trig = n.triggered_action ? `<span class="triggered-chip">已觸發 ${n.triggered_action}</span>` : "";
        return `
          <a class="ap-news-card" href="${n.link || "#"}" target="_blank" rel="noopener noreferrer">
            <div class="news-meta">
              <div class="news-meta-left">
                <span class="news-sym mono">${n.symbol}</span>
                <span>${n.publisher || "Yahoo Finance"}</span>
                <span>· ${fmtTimeAgo(n.published_at)}</span>
              </div>
              <span class="signal-badge ${n.impact_code}">${n.impact} (${n.score > 0 ? "+" : ""}${n.score})</span>
            </div>
            <div class="news-title">${n.title}</div>
            ${cats || trig ? `<div class="catalyst-tags">${trig}${cats}</div>` : ""}
          </a>
        `;
      })
      .join("");
  }

  function renderAutopilotAudit(d) {
    const aud = d.audit || {};
    const renderMini = (list, emptyMsg) => {
      if (!list || !list.length) return `<div class="empty-state">${emptyMsg}</div>`;
      return list
        .map(
          (a) => `
          <div class="audit-mini-card">
            <div class="action-top">
              <div class="action-badges">
                <span class="side-pill ${a.side}">${a.side}</span>
                <span class="news-sym mono">${a.strategy_id} · ${a.symbol}</span>
                <span class="catalyst-chip">${a.trigger_type}</span>
              </div>
              <span class="mono ${dirClass(a.decision_edge_pct)}" style="font-weight:700">${fmtSignedPct(a.decision_edge_pct)}</span>
            </div>
            <div class="alert-detail mono">成交 $${fmtNum(a.price, 2)} → 現價 $${fmtNum(a.current_price, 2)}</div>
            <div class="action-reason">${a.reason}</div>
          </div>
        `
        )
        .join("");
    };

    $("ap-best-actions").innerHTML = renderMini(aud.best_actions, "尚無足夠決策數據。");
    $("ap-worst-actions").innerHTML = renderMini(aud.worst_actions, "尚無足夠決策數據。");

    const reviews = d.reviews || [];
    $("ap-review-count").textContent = `${reviews.length} 次檢討`;
    const listEl = $("ap-review-list");
    if (!reviews.length) {
      listEl.innerHTML = `<div class="empty-state">尚未存檔雙週檢討。系統已自動開始 24/7 累計實盤與 Action 數據，兩星期後回來即可一鍵檢討！</div>`;
      return;
    }

    listEl.innerHTML = reviews
      .map(
        (r) => `
        <div class="review-card">
          <div class="review-card-top">
            <span class="review-badge">第 ${r.review_number} 次雙週檢討</span>
            <span class="alert-time mono">${r.date_label}</span>
          </div>
          <div class="alert-detail mono">總報酬 ${fmtSignedPct(r.total_return_pct)} vs SPY ${fmtSignedPct(r.spy_return_pct)} · 勝率 ${r.win_rate_pct ?? "--"}%</div>
          <div class="alert-detail">好決策 <span class="up">${r.good_count}</span> / 待檢討 <span class="down">${r.bad_count}</span></div>
          ${r.user_note ? `<div class="alert-title">檢討筆記：${r.user_note}</div>` : ""}
        </div>
      `
      )
      .join("");
  }

  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    if (IS_STATIC_PAGES) {
      $("nav-terminal-btn")?.classList.add("hidden");
      $("settings-btn")?.classList.add("hidden");
      $("apd-load-terminal-btn")?.classList.add("hidden");
      $("ap-tick-btn").textContent = "刷新最新數據";
      $("ap-review-form")?.classList.add("hidden");
    } else {
      initCharts();
      connectSSE();
    }
    loadAutopilot(true);
    setInterval(() => {
      if (state.activeView === "autopilot") {
        loadAutopilot(true);
      }
    }, IS_STATIC_PAGES ? 60000 : 30000);
  });
})();
