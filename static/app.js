const $ = (id) => document.getElementById(id);

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const host = window.location.hostname || "localhost";

function serviceUrls() {
  const ep = latestOverview?.endpoints || {};
  const strataPort = ep.strata_port || 8080;
  const comfyPort = ep.comfy_port || 8188;
  const proto = window.location.protocol === "https:" ? "https:" : "http:";
  const strataBase = ep.strata_public_url
    ? String(ep.strata_public_url).replace(/\/$/, "")
    : `${proto}//${host}:${strataPort}`;
  const comfyUrl = ep.comfy_public_url
    ? String(ep.comfy_public_url).replace(/\/$/, "") + "/"
    : `${proto}//${host}:${comfyPort}/`;
  return { strataBase, comfyUrl };
}
let latestOverview = null;
let currentTab = "overview";
let logTimer = null;
let assetScope = "all";
let assetItems = [];
let assetReqSeq = 0;
let workflowItems = [];
let workflowReqSeq = 0;
let editingWorkflowPath = null;
let editorWorkflowPath = null;
const selectedAssetKeys = new Set();
let activeModalAsset = null;
let pendingConfirmAction = null;
let lastSeenTransitionError = "";
let logStickBottom = true;
let chartHistory = [];
let ovHistory = [];
let ovRecentOutputs = [];
let lastOvThumbsFetch = 0;
let chartRange = "3m";
let chartRangeStale = false;
let lastRangeFetch = 0;
let chartSummary = null;
let monitorShowPeak = true;
let monitorWorkloads = null;
let monitorWorkloadTab = "inference";
let lastWorkloadsFetch = 0;
const sparkStore = {};
let strataConfig = null;
let strataConfigPromise = null;
let strataFormInitial = {};
let comfyJobsData = null;
let lastComfyJobsFetch = 0;
let modalMetaData = null;
let presetData = null;
let pgImageDataUrl = null;
let snippetKind = "curl";
let notifyEnabled = (typeof localStorage !== "undefined" && localStorage.getItem("aiNotifyEnabled") === "1");
let authRequired = false;
let readonlyMode = false;
let appStarted = false;

const RANGE_LABELS = {
  "3m": "最近 3 分钟 · 2 秒内存实时",
  "1h": "最近 1 小时 · 15 秒聚合",
  "6h": "最近 6 小时 · 15 秒聚合",
  "24h": "最近 24 小时 · 15 秒聚合",
  "7d": "最近 7 天 · 5 分钟归档",
  "30d": "最近 30 天 · 5 分钟归档",
};

function debounce(fn, ms = 250) {
  let t = null;
  return (...args) => {
    if (t) clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}

function toast(msg, kind = "info") {
  const root = $("toast-root");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  root.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

function copyText(text) {
  if (!text || text.includes("当前未运行")) {
    toast("当前无可复制内容", "error");
    return;
  }
  const done = () => toast(`已复制: ${text}`, "ok");
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done));
  } else {
    fallbackCopy(text, done);
  }
}

function fallbackCopy(text, cb) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try {
    document.execCommand("copy");
    cb();
  } catch {
    toast("复制失败，请手动选中复制", "error");
  } finally {
    ta.remove();
  }
}

function fmtGiB(bytes) {
  return (bytes / (1024 ** 3)).toFixed(1);
}

function fmtBytes(bytes) {
  if (bytes >= 1024 ** 3) return `${(bytes / (1024 ** 3)).toFixed(2)} GiB`;
  if (bytes >= 1024 ** 2) return `${(bytes / (1024 ** 2)).toFixed(1)} MiB`;
  return `${(bytes / 1024).toFixed(0)} KiB`;
}

function fmtUptime(sec) {
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (d > 0) return `${d}天 ${h}小时`;
  if (h > 0) return `${h}小时 ${m}分`;
  return `${m}分钟`;
}

function fmtClockTime(ts) {
  if (!ts) return "--:--:--";
  const d = new Date(ts * 1000);
  return d.toTimeString().slice(0, 8);
}

function fmtDateTimeSec(ts) {
  if (!ts) return "--";
  const d = new Date(ts * 1000);
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return `${mm}-${dd} ${d.toTimeString().slice(0, 8)}`;
}

const ALERT_ICON_SVG = `<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>`;
const PLAY_ICON_SVG = `<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="6 4 20 12 6 20 6 4"/></svg>`;

function presetIconSvg(target) {
  if (target === "comfyui") {
    return `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/></svg>`;
  }
  if (target === "glimmer") {
    return `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z"/></svg>`;
  }
  if (target === "nemochonk") {
    return `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8"/><path d="M12 4v16M4 12h16M7 7l10 10M17 7L7 17"/></svg>`;
  }
  return `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 1v3M15 1v3M9 20v3M15 20v3M1 9h3M1 15h3M20 9h3M20 15h3"/></svg>`;
}

function renderSpark(svgId, seriesOrValues, minY, maxY, color, unit, times = [], opts = {}) {
  const svg = $(svgId);
  if (!svg) return;
  const series = Array.isArray(seriesOrValues) && seriesOrValues.length > 0 && typeof seriesOrValues[0] === "object"
    ? seriesOrValues
    : [{ label: "", color, values: seriesOrValues || [] }];
  const isResp = svg.dataset.responsive === "1";
  const measuredW = isResp ? Math.round(svg.getBoundingClientRect().width || 0) : 0;
  const measuredH = isResp ? Math.round(svg.getBoundingClientRect().height || 0) : 0;
  const W = isResp && measuredW >= 240 ? measuredW : (Number(svg.dataset.w) || 420);
  const H = isResp && measuredH >= 100 ? measuredH : (Number(svg.dataset.h) || (isResp && W < 500 ? 160 : 132));
  if (isResp) svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const padX = W > 600 ? 16 : 10;
  const padTop = W > 600 ? 24 : 22;
  const padBot = W > 600 ? 24 : 20;
  const axisFont = isResp ? "11.5" : "10";
  const topFont = isResp ? "11.5" : "10.5";
  const len = series[0]?.values?.length || 0;
  if (len < 2) {
    sparkStore[svgId] = null;
    svg.innerHTML = `<text x="50%" y="54%" text-anchor="middle" fill="#52525b" font-size="12">等待采样...</text>`;
    return;
  }
  const allVals = [];
  for (const s of series) {
    for (const v of (s.values || [])) {
      if (v != null && Number.isFinite(Number(v))) allVals.push(Number(v));
    }
  }
  if (!allVals.length) {
    sparkStore[svgId] = null;
    svg.innerHTML = `<text x="50%" y="54%" text-anchor="middle" fill="#52525b" font-size="12">暂无该项历史数据...</text>`;
    return;
  }
  const hi = Math.max(maxY, ...allVals, minY + 1);
  const lo = Math.min(minY, ...allVals);
  const span = Math.max(1e-6, hi - lo);
  const plotH = H - padTop - padBot;
  const stepX = (W - padX * 2) / Math.max(1, len - 1);
  const alwaysDate = Boolean(opts && opts.alwaysDate);
  sparkStore[svgId] = { series, times, unit, color, W, H, padX, padTop, padBot, lo, hi, span, plotH, stepX, len, alwaysDate };

  const primaryCount = series.filter((s) => !s.dashed).length;
  const paths = series.map((s) => {
    const vals = s.values || [];
    const segs = [];
    let cur = [];
    vals.forEach((v, i) => {
      if (v == null || !Number.isFinite(Number(v))) {
        if (cur.length) { segs.push(cur); cur = []; }
        return;
      }
      const x = padX + i * stepX;
      const y = H - padBot - ((Number(v) - lo) / span) * plotH;
      cur.push([x.toFixed(1), y.toFixed(1)]);
    });
    if (cur.length) segs.push(cur);
    if (!segs.length) return "";
    const width = s.width || (s.dashed ? 1.5 : 2);
    const dash = s.dashed ? ` stroke-dasharray="4,3" stroke-opacity="0.78"` : "";
    return segs.map((pts) => {
      if (pts.length === 1) {
        return `<circle cx="${pts[0][0]}" cy="${pts[0][1]}" r="2.2" fill="${s.color}"/>`;
      }
      const line = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0]},${p[1]}`).join(" ");
      let area = "";
      if (!s.dashed && !s.noArea) {
        const alpha = primaryCount === 1 ? "0.10" : "0.05";
        area = `<path d="${line} L${pts[pts.length - 1][0]},${H - padBot} L${pts[0][0]},${H - padBot} Z" fill="${s.color}" fill-opacity="${alpha}"/>`;
      }
      return `${area}<path d="${line}" fill="none" stroke="${s.color}" stroke-width="${width}"${dash} stroke-linejoin="round" stroke-linecap="round"/>`;
    }).join("");
  }).join("");

  let threshSvg = "";
  if (opts && opts.thresholdY != null && opts.thresholdY >= lo && opts.thresholdY <= hi) {
    const ty = (H - padBot - ((opts.thresholdY - lo) / span) * plotH).toFixed(1);
    const tColor = opts.thresholdColor || "#dc2626";
    const lColor = opts.thresholdLabelColor || tColor;
    threshSvg = `<line x1="${padX}" y1="${ty}" x2="${W - padX}" y2="${ty}" stroke="${tColor}" stroke-width="1" stroke-dasharray="4,3" opacity="0.75"/>`;
    if (opts.thresholdLabel) {
      const ly = Math.max(padTop + 9, Number(ty) - 3);
      threshSvg += `<text x="${W - padX - 2}" y="${ly}" text-anchor="end" fill="${lColor}" font-size="10">${esc(opts.thresholdLabel)}</text>`;
    }
  }

  let legendSvg = "";
  if (!opts || !opts.hideLegend) {
    let rightCursor = W - padX;
    const labeled = series.filter((s) => s.label);
    for (let i = labeled.length - 1; i >= 0; i--) {
      const s = labeled[i];
      const approxW = String(s.label).length * 9 + 20;
      const lx = rightCursor - approxW;
      if (lx < 110) break;
      legendSvg += `<circle cx="${lx + 4}" cy="11" r="3" fill="${s.color}" opacity="${s.dashed ? 0.75 : 1}"/><text x="${lx + 11}" y="14.5" fill="#52525b" font-size="10">${esc(s.label)}</text>`;
      rightCursor = lx - 8;
    }
  }

  let xAxisSvg = "";
  if (times && times.length >= 2) {
    const fmtT = (ts) => (alwaysDate || chartRange !== "3m") ? fmtDateTimeSec(ts) : fmtClockTime(ts);
    const t0 = fmtT(times[0]);
    const t1 = fmtT(times[times.length - 1]);
    xAxisSvg = `
      <text x="${padX}" y="${H - 6}" fill="#52525b" font-size="${axisFont}">${esc(t0)}</text>
      <text x="${W - padX}" y="${H - 6}" text-anchor="end" fill="#52525b" font-size="${axisFont}">${esc(t1)}</text>
    `;
  }

  const hiLabel = hi >= 100 || hi === Math.round(hi) ? Math.round(hi) : hi.toFixed(1);
  svg.innerHTML = `
    <line x1="${padX}" y1="${padTop}" x2="${W - padX}" y2="${padTop}" stroke="#e4e4e7" stroke-dasharray="3,3"/>
    <line x1="${padX}" y1="${padTop + plotH / 2}" x2="${W - padX}" y2="${padTop + plotH / 2}" stroke="#e4e4e7" stroke-dasharray="3,3"/>
    <line x1="${padX}" y1="${H - padBot}" x2="${W - padX}" y2="${H - padBot}" stroke="#e4e4e7"/>
    ${threshSvg}
    ${paths}
    <text x="${padX + 2}" y="14" fill="#52525b" font-size="${topFont}">上限 ${hiLabel}${esc(unit)}</text>
    ${legendSvg}
    ${xAxisSvg}
    <g class="spark-hover"></g>
  `;
}

function fmtNum(v) {
  if (v == null || Number.isNaN(Number(v))) return "--";
  const n = Number(v);
  return Math.abs(n - Math.round(n)) < 1e-6 ? String(Math.round(n)) : n.toFixed(1);
}

function attachSparkHover(svg) {
  if (!svg) return;
  svg.addEventListener("mousemove", (ev) => {
    const st = sparkStore[svg.id];
    if (!st || st.len < 2) return;
    const rect = svg.getBoundingClientRect();
    if (!rect.width) return;
    const xv = ((ev.clientX - rect.left) / rect.width) * st.W;
    let idx = Math.round((xv - st.padX) / st.stepX);
    idx = Math.max(0, Math.min(st.len - 1, idx));
    const x = st.padX + idx * st.stepX;
    const hoverG = svg.querySelector(".spark-hover");
    if (!hoverG) return;
    let items = `<line x1="${x.toFixed(1)}" y1="${st.padTop}" x2="${x.toFixed(1)}" y2="${st.H - st.padBot}" stroke="#94a3b8" stroke-width="1" stroke-dasharray="3,3"/>`;
    const rows = [];
    const ts = st.times && st.times[idx];
    for (const s of st.series) {
      const v = s.values ? s.values[idx] : null;
      if (v == null || Number.isNaN(Number(v))) continue;
      const y = st.H - st.padBot - ((Number(v) - st.lo) / st.span) * st.plotH;
      const rowUnit = s.unit != null ? s.unit : (st.unit || "");
      items += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.5" fill="${s.color}" stroke="#fff" stroke-width="1.5"/>`;
      rows.push(`<div class="tt-row"><span class="tt-dot" style="background:${s.color}"></span>${s.label ? esc(s.label) + ": " : ""}<strong>${fmtNum(v)}${esc(rowUnit)}</strong></div>`);
    }
    hoverG.innerHTML = items;
    const card = svg.closest(".chart-card");
    if (!card) return;
    let tt = card.querySelector(".spark-tooltip");
    if (!tt) {
      tt = document.createElement("div");
      tt.className = "spark-tooltip hidden";
      card.appendChild(tt);
    }
    const tsText = (!st.alwaysDate && chartRange === "3m") ? fmtClockTime(ts) : fmtDateTimeSec(ts);
    tt.innerHTML = `<div class="tt-time">${esc(tsText)}</div>${rows.join("")}`;
    tt.classList.remove("hidden");
    const cardRect = card.getBoundingClientRect();
    let left = ev.clientX - cardRect.left + 12;
    let top = ev.clientY - cardRect.top - 8;
    const ttW = tt.offsetWidth || 130;
    if (left + ttW > cardRect.width) left = ev.clientX - cardRect.left - ttW - 12;
    if (top < 0) top = 0;
    tt.style.left = `${Math.max(0, left)}px`;
    tt.style.top = `${Math.max(0, top)}px`;
  });
  svg.addEventListener("mouseleave", () => {
    const hoverG = svg.querySelector(".spark-hover");
    if (hoverG) hoverG.innerHTML = "";
    const card = svg.closest(".chart-card");
    const tt = card && card.querySelector(".spark-tooltip");
    if (tt) tt.classList.add("hidden");
  });
}

function deepMerge(base, patch) {
  if (patch === null || typeof patch !== "object" || Array.isArray(patch)) return patch;
  const out = (base && typeof base === "object" && !Array.isArray(base)) ? { ...base } : {};
  for (const k of Object.keys(patch)) {
    const pv = patch[k];
    const bv = out[k];
    out[k] = (pv && typeof pv === "object" && !Array.isArray(pv)) ? deepMerge(bv, pv) : pv;
  }
  return out;
}

function renderOverview(data) {
  if (data && data.__partial && latestOverview) {
    data = deepMerge(latestOverview, data);
  }
  latestOverview = data;
  const sys = data.system || {};
  const gpu = data.gpu || {};
  const strata = data.strata || {};
  const comfy = data.comfyui || {};
  const trans = data.transition || {};
  const mode = data.active_mode;

  // Notifications & mode-change preset refresh always run even when tab is hidden
  handleNotifications(data, trans, mode);
  if (window.__lastActiveMode && window.__lastActiveMode !== mode) {
    setTimeout(() => loadPresets(true), 1200);
  }
  window.__lastActiveMode = mode;

  if (typeof document !== "undefined" && document.hidden) return;

  // Sidebar & Topbar
  const ramGiB = sys.ram ? Math.round(sys.ram.total_bytes / (1024 ** 3)) : 0;
  const gpuName = gpu.name || "GPU";
  const vramG = gpu.vram_total_mib ? `${Math.round(gpu.vram_total_mib / 1024)} GiB` : "";
  const hwLine = `${gpuName}${vramG ? ` (${vramG})` : ""}${ramGiB ? ` · ${ramGiB} GiB RAM` : ""}${sys.cpu_model ? ` · ${sys.cpu_model}` : ""}`;
  document.title = sys.hostname ? `AI Console · ${sys.hostname}` : "AI Console · 算力调度台";
  $("hw-summary").textContent = hwLine;
  const mockBadge = $("mock-mode-badge");
  if (mockBadge) {
    const isMock = String(gpu.driver_version || "").toLowerCase().includes("mock") || String(sys.os || "").toLowerCase().includes("mock");
    mockBadge.classList.toggle("hidden", !isMock);
  }
  const turingChip = $("turing-chip");
  if (turingChip) {
    turingChip.classList.toggle("hidden", !sys.turing_unlocked);
    if (sys.turing_unlocked) turingChip.textContent = "turing-unlock 已启用";
  }
  $("driver-chip").textContent = gpu.available ? `驱动 ${gpu.driver_version}` : "驱动 --";
  $("host-meta").textContent = `${sys.hostname || host} · ${sys.user || "--"}`;
  const uptimeValEl = $("uptime-val");
  if (uptimeValEl) uptimeValEl.textContent = fmtUptime(sys.uptime_s || 0);
  const uptimePillEl = $("uptime-pill");
  if (uptimePillEl) {
    uptimePillEl.title = `${sys.user || "--"} · ${sys.os || "Linux"} · ${sys.kernel || ""}`.trim();
  }

  const activePresetObj = (presetData?.presets || []).find((p) => {
    if (presetData?.active_preset_id) return p.id === presetData.active_preset_id;
    return presetTarget(p) === mode;
  });
  const activeModeLabel = activePresetObj ? presetLabel(activePresetObj) : (MODE_LABELS[mode] || mode || "待机");
  const shortModeName = MODE_LABELS[mode] || mode || "待机";

  const pill = $("top-status-pill");
  const pillText = $("top-status-text");
  pill.className = "status-pill";
  pill.title = `实时遥测 · ${activeModeLabel}`;
  if (trans.switching) {
    pill.classList.add("idle");
    pillText.textContent = "模式切换中...";
  } else if (isLlmMode(mode)) {
    pill.classList.add(mode === "glimmer" ? "active-glimmer" : mode === "nemochonk" ? "active-nemochonk" : "active-qwen4");
    pillText.textContent = strata.loaded ? `${shortModeName} 运行中` : `${shortModeName} 加载中...`;
  } else if (mode === "comfyui") {
    pill.classList.add("active-comfyui");
    pillText.textContent = "ComfyUI 运行中";
  } else if (mode === "conflict") {
    pill.classList.add("conflict");
    pillText.textContent = "多服务冲突";
  } else {
    pill.classList.add("idle");
    pillText.textContent = "全部待机";
  }

  // Health alerts & transition banner
  renderAlerts(computeAlerts(data));
  const banner = $("transition-banner");
  const busy = Boolean(trans.switching);
  if (busy) {
    banner.classList.remove("hidden");
    $("transition-text").textContent = trans.message || "正在切换模型服务...";
    lastSeenTransitionError = "";
  } else {
    banner.classList.add("hidden");
    if (trans.last_error && trans.last_error !== lastSeenTransitionError) {
      lastSeenTransitionError = trans.last_error;
      toast(`切换失败: ${trans.last_error}`, "error");
    }
  }

  // Overview DOM is only updated while the overview tab is visible.
  if (currentTab === "overview") {
    // Dynamic URLs matching browser host & backend configured ports
    const { strataBase, comfyUrl } = serviceUrls();
    const qwen4Url = `${strataBase}/`;
    $("url-comfy").textContent = comfyUrl;
    $("open-comfy").href = comfyUrl;
    $("url-qwen4").textContent = qwen4Url;
    $("open-qwen4").href = qwen4Url;

    document.querySelectorAll("#mode-cards .mode-card").forEach((c) => c.classList.toggle("disabled", busy));
    $("btn-stop-all").disabled = busy || readonlyMode;

    // 6 Overview KPI & Host Cards
    if (gpu.available) {
      const vramUsedG = (gpu.vram_used_mib / 1024).toFixed(1);
      const vramTotG = (gpu.vram_total_mib / 1024).toFixed(1);
      $("kpi-vram-val").textContent = `${vramUsedG}/${vramTotG} GiB`;
      $("kpi-vram-pct").textContent = `${gpu.vram_pct}%`;
      $("kpi-vram-bar").style.width = `${Math.min(100, gpu.vram_pct)}%`;
      $("kpi-vram-foot").textContent = `驱动可用余量 ${Number(gpu.vram_free_mib || 0).toLocaleString()} MiB`;

      $("kpi-gpu-thermal").textContent = `${Math.round(gpu.temp_c)}°C · ${Math.round(gpu.power_w)} W`;
      $("kpi-gpu-foot").textContent = `上限 ${Math.round(gpu.power_limit_w || 0)} W · 算力 ${gpu.util_pct}% · SM ${gpu.clock_sm_mhz} MHz`;
    }
    const inferLabelEl = $("kpi-infer-label");
    const inferBadgeEl = $("kpi-infer-badge");
    const inferValEl = $("kpi-infer-val");
    const inferFootEl = $("kpi-infer-foot");
    if (inferValEl) {
      if (isLlmMode(mode)) {
        const liveTps = strata.live?.tok_s;
        const lastReq = strata.last_request;
        inferLabelEl.textContent = "推理速度";
        if (liveTps != null) {
          inferBadgeEl.textContent = "实时";
          inferBadgeEl.className = "mini-badge green";
          inferValEl.textContent = `${liveTps} tok/s`;
          inferFootEl.textContent = `已生成 ${strata.live?.generated ?? 0} tokens · 排队 ${strata.live?.queued ?? 0}`;
        } else if (lastReq && lastReq.decode_tok_s != null) {
          inferBadgeEl.textContent = "最近请求";
          inferBadgeEl.className = "mini-badge neutral";
          inferValEl.textContent = `${lastReq.decode_tok_s} tok/s`;
          inferFootEl.textContent = `Prefill ${lastReq.prefill_tok_s ?? "--"} t/s · TTFT ${lastReq.ttft_s ?? "--"}s · 命中 ${lastReq.hit_rate_pct ?? "--"}%`;
        } else {
          inferBadgeEl.textContent = strata.loaded ? "就绪" : "加载中";
          inferBadgeEl.className = strata.loaded ? "mini-badge green" : "mini-badge warn";
          inferValEl.textContent = strata.loaded ? "已加载" : "启动中";
          inferFootEl.textContent = `${strata.model_id || activeModeLabel} · 排队 ${strata.live?.queued ?? 0}`;
        }
      } else if (mode === "comfyui") {
        inferLabelEl.textContent = "ComfyUI 队列";
        inferBadgeEl.textContent = comfy.queue_running > 0 ? "生成中" : "空闲";
        inferBadgeEl.className = comfy.queue_running > 0 ? "mini-badge blue" : "mini-badge neutral";
        inferValEl.textContent = `运行 ${comfy.queue_running ?? 0} · 排队 ${comfy.queue_pending ?? 0}`;
        const pct = comfy.ws?.progress?.pct;
        inferFootEl.textContent = pct != null ? `当前节点进度 ${pct}%` : (comfy.recent_images?.length ? `最近出图 ${comfy.recent_images[0]}` : "等待队列任务");
      } else {
        inferLabelEl.textContent = "推理状态";
        inferBadgeEl.textContent = "待机";
        inferBadgeEl.className = "mini-badge neutral";
        inferValEl.textContent = "显存空闲";
        inferFootEl.textContent = "在下方切换模型或生图工作流";
      }
    }

    // Overview live chart: Strata's native Decode / Prefill performance history.
    const ovHist = ovHistory.length ? ovHistory : (Array.isArray(data.history) ? data.history : []);
    const strataActive = isLlmMode(mode) && strata.reachable;
    let perfHist = [];
    if (strataActive) {
      if (Array.isArray(strata.performance_history) && strata.performance_history.length) {
        perfHist = strata.performance_history.slice(-90);
      } else if (Array.isArray(strata.recent_requests) && strata.recent_requests.length) {
        // Compatibility fallback for older Strata versions without native history.
        perfHist = strata.recent_requests.slice().reverse().map((r) => ({
          ts: r.time ?? data.timestamp,
          decode_tok_s: r.decode_tok_s,
          prefill_tok_s: r.prefill_tok_s,
        })).slice(-90);
      } else {
        perfHist = ovHist;
      }
    }
    const perfTimes = perfHist.map((x) => x.ts);
    const lastPerf = perfHist.length ? perfHist[perfHist.length - 1] : {};
    const decodeNow = strataActive
      ? (lastPerf.decode_tok_s ?? strata.live?.tok_s ?? strata.last_request?.decode_tok_s)
      : null;
    const prefillNow = strataActive
      ? (lastPerf.prefill_tok_s ?? strata.last_request?.prefill_tok_s)
      : null;
    $("strata-title").textContent = `Strata 推理性能 · ${strataActive ? (activeModeLabel || shortModeName) : "待机"}`;
    $("strata-decode-badge").textContent = `Decode ${decodeNow != null ? fmtNum(decodeNow) : "--"} tok/s`;
    $("strata-prefill-badge").textContent = `Prefill ${prefillNow != null ? fmtNum(prefillNow) : "--"} tok/s`;
    renderSpark("chart-ov-live", [
      { label: "Decode (tok/s)", color: "#2563eb", unit: " tok/s", values: perfHist.map((x) => x.decode_tok_s) },
      { label: "Prefill (tok/s)", color: "#71717a", unit: " tok/s", dashed: true, values: perfHist.map((x) => x.prefill_tok_s) },
    ], 0, 100, "#2563eb", " tok/s", perfTimes, { hideLegend: true });

    // Host system cards (within the same 6-card row)
    const cpuTempTxt = sys.cpu_temp_c != null ? `${sys.cpu_temp_c}°C` : "--°C";
    $("cpu-threads").textContent = cpuTempTxt;
    $("cpu-pct").textContent = `${sys.cpu_pct ?? "--"}%`;
    const load = sys.load_avg || ["--", "--", "--"];
    $("cpu-load").textContent = `${sys.cpu_threads || "--"} 线程 · 负载 ${load[0]}/${load[1]}/${load[2]}`;

    if (sys.ram) {
      $("ram-pct").textContent = `${sys.ram.pct}%`;
      $("ram-used").textContent = `${fmtGiB(sys.ram.used_bytes)}/${fmtGiB(sys.ram.total_bytes)} GiB`;
      $("ram-bar").style.width = `${Math.min(100, sys.ram.pct)}%`;
      $("ram-avail").textContent = `可用约 ${fmtGiB(sys.ram.available_bytes)} GiB`;
    }
    if (sys.swap) {
      $("swap-line").textContent = `Swap ${fmtGiB(sys.swap.used_bytes)}/${fmtGiB(sys.swap.total_bytes)} GiB (${sys.swap.pct ?? 0}%)`;
    }
    if (sys.disk) {
      const dTemp = sys.disk.temp_c != null ? `${sys.disk.temp_c}°C` : "--°C";
      $("disk-pct").textContent = `${sys.disk.pct}%`;
      $("disk-used").textContent = `${fmtGiB(sys.disk.used_bytes)}/${fmtGiB(sys.disk.total_bytes)} GiB`;
      $("disk-bar").style.width = `${Math.min(100, sys.disk.pct)}%`;
      $("disk-free").textContent = `余 ${fmtGiB(sys.disk.free_bytes)} GiB · ${dTemp} · 读 ${sys.disk.read_mb_s ?? 0}/写 ${sys.disk.write_mb_s ?? 0} MB/s`;
    }

    // GPU telemetry
    if (gpu.available) {
      const tempEl = $("gpu-temp");
      tempEl.textContent = `${Math.round(gpu.temp_c)}°C`;
      tempEl.className = gpu.temp_c >= 72 ? "temp-pill warm" : "temp-pill";

      $("gpu-vram-text").textContent = `${gpu.vram_used_mib.toLocaleString()} / ${gpu.vram_total_mib.toLocaleString()} MiB (${gpu.vram_pct}%)`;
      $("gpu-vram-bar").style.width = `${Math.min(100, gpu.vram_pct)}%`;

      $("gpu-pwr-text").textContent = `${gpu.power_w} / ${gpu.power_limit_w} W (${gpu.power_pct}%)`;
      $("gpu-pwr-bar").style.width = `${Math.min(100, gpu.power_pct)}%`;

      $("gpu-util-text").textContent = `${gpu.util_pct}%`;
      $("gpu-util-bar").style.width = `${Math.min(100, gpu.util_pct)}%`;
    }

    // Mode cards: config-driven presets
    renderModeCards();

    $("svc-dot-comfy").classList.toggle("on", mode === "comfyui");
    $("svc-dot-qwen4").classList.toggle("on", isLlmMode(mode) && strata.loaded);
    updateComfySection(data);
  }

  // Strata tab DOM is only rebuilt while on the strata tab.
  if (currentTab === "strata") {
    const { strataBase } = serviceUrls();
    const baseUrl = `${strataBase}/v1`;
    $("api-base-url").textContent = baseUrl;
    if (isLlmMode(mode) && strata.model_id) {
      $("api-model-id").textContent = strata.model_id;
    } else {
      $("api-model-id").textContent = "当前未运行对话模型";
    }
    $("pg-model-hint").textContent = (isLlmMode(mode) && strata.loaded)
      ? `模型就绪：${strata.model_id || MODE_LABELS[mode] || mode}`
      : "对话模型未就绪（需在「调度总览」切换至 Strata 对话服务并加载）";
    renderSnippet();

    const lineEl = $("recent-infer-line");
    if (isLlmMode(mode) && strata.last_request) {
      const r = strata.last_request;
      lineEl.textContent = `最近推理: ${fmtClockTime(r.time)} · 输入 ${r.prompt_tokens} (缓存 ${r.reused_tokens}) · Prefill ${r.prefill_tok_s ?? "--"} t/s · 输出 ${r.output_tokens} · Decode ${r.decode_tok_s ?? "--"} t/s · 命中 ${r.hit_rate_pct}% · TTFT ${r.ttft_s}s`;
    } else if (mode === "comfyui" && comfy.reachable) {
      const qInfo = comfy.queue_running > 0 ? `正在生图 (${comfy.queue_running} 任务)` : `队列空闲 (待处理 ${comfy.queue_pending})`;
      const recent = comfy.recent_images && comfy.recent_images.length ? ` · 最近出图: ${comfy.recent_images[0]}` : "";
      lineEl.textContent = `ComfyUI ${comfy.version || ""} (${comfy.pytorch_version || ""}) · ${qInfo}${recent}`;
    } else if (isLlmMode(mode)) {
      lineEl.textContent = `Strata ${MODE_LABELS[mode] || mode} 已就绪，暂无本轮推理统计（可前往日志中心查看历史）`;
    } else {
      lineEl.textContent = "当前无运行中的推理/生图任务";
    }
    updateStrataSection(data);
  }

  // Monitor KPIs & charts are only rebuilt while the monitor tab is visible.
  if (currentTab === "monitor") {
    updateMonitorKpis(data);
    renderMonitor();
  }
}

function computeAlerts(data) {
  const alerts = [];
  const gpu = data.gpu || {};
  const sys = data.system || {};
  const th = data.thresholds || {};
  const tempWarn = th.gpu_temp_warn_c ?? 78;
  const diskWarn = th.disk_free_warn_gib ?? 50;
  const swapWarn = th.swap_used_warn_mib ?? 512;

  // Low VRAM headroom is informational only: it is recorded in the backend
  // event history + ai-console journal (see app.py), not raised as a UI alert.
  if (gpu.available && gpu.temp_c >= tempWarn) {
    alerts.push({ level: "danger", text: `GPU 温度 ${gpu.temp_c}°C 达到告警阈值 ${tempWarn}°C` });
  }
  if (gpu.throttle_active && (gpu.throttle_reasons || []).length) {
    alerts.push({ level: "warn", text: `GPU 出现热/硬件限频：${gpu.throttle_reasons.join(", ")}` });
  }
  if (sys.disk && sys.disk.free_bytes < diskWarn * 1024 ** 3) {
    alerts.push({
      level: "warn",
      text: `NVMe 可用空间不足：仅剩 ${fmtGiB(sys.disk.free_bytes)} GiB（阈值 ${diskWarn} GiB）`,
    });
  }
  if (sys.swap && sys.swap.used_bytes > swapWarn * 1024 ** 2) {
    alerts.push({
      level: "warn",
      text: `Swap 使用量异常增长：已用 ${fmtGiB(sys.swap.used_bytes)} GiB（阈值 ${swapWarn} MiB）`,
    });
  }
  return alerts;
}

function renderAlerts(alerts) {
  const bar = $("global-alert-bar");
  const box = $("overview-alert-box");
  const chip = $("top-alert-chip");
  const chipText = $("top-alert-text");
  if (box) box.innerHTML = "";
  if (!alerts.length) {
    bar.classList.add("hidden");
    bar.innerHTML = "";
    chip.classList.add("hidden");
    return;
  }
  bar.classList.remove("hidden");
  bar.innerHTML = `${ALERT_ICON_SVG}<strong>健康告警</strong>` + alerts.map((a) => `<span class="alert-item">• ${esc(a.text)}</span>`).join("");
  chip.classList.remove("hidden");
  if (chipText) chipText.textContent = `${alerts.length} 项告警`;
}

function isLlmMode(mode) {
  return mode === "qwen4" || mode === "glimmer" || mode === "nemochonk";
}

const MODE_LABELS = {
  qwen4: "Qwen4",
  glimmer: "Glimmer",
  nemochonk: "NemoChonk",
  comfyui: "ComfyUI",
  stopped: "待机",
  conflict: "冲突",
};

function updateMonitorKpis(data) {
  if (!$("mon-gpu-thermal")) return;
  const sys = data.system || {};
  const gpu = data.gpu || {};
  const strata = data.strata || {};
  const th = data.thresholds || {};
  const load = sys.load_avg || ["--", "--", "--"];
  const swap = sys.swap || {};
  const net = sys.network || {};
  const dk = sys.disk || {};

  // Card 1: GPU thermal / clocks / throttle
  const fanTxt = gpu.fan_pct != null && gpu.fan_pct >= 0 ? `风扇 ${gpu.fan_pct}%` : "风扇 N/A";
  $("mon-gpu-pstate").textContent = `P-State ${gpu.pstate || "--"} · ${fanTxt}`;
  $("mon-gpu-thermal").textContent = gpu.available ? `${gpu.temp_c}°C · ${gpu.power_w} W` : "GPU 不可用";
  const thrWarn = gpu.throttle_reasons || [];
  const thrAll = gpu.throttle_reasons_all || [];
  let thrStatus = "限频: 无";
  if (thrWarn.length) {
    thrStatus = `限频告警: ${thrWarn.join(",")}`;
  } else if (thrAll.includes("sw_power_cap")) {
    thrStatus = `功耗墙封顶 (${gpu.power_limit_w ?? 250}W 正常)`;
  }
  $("mon-gpu-clocks").textContent = `SM ${gpu.clock_sm_mhz ?? "--"} MHz · Mem ${gpu.clock_mem_mhz ?? "--"} MHz · ${thrStatus}`;
  const gpuCard = $("mon-card-gpu");
  if (gpuCard) {
    gpuCard.classList.toggle("danger", Boolean(gpu.available && gpu.temp_c >= (th.gpu_temp_warn_c ?? 78)));
    gpuCard.classList.toggle("warn", Boolean(gpu.throttle_active) && !(gpu.temp_c >= (th.gpu_temp_warn_c ?? 78)));
  }

  // Card 2: Free VRAM & memory controller bandwidth
  $("mon-vram-bw").textContent = `显存带宽 ${gpu.mem_util_pct ?? "--"}%`;
  $("mon-vram-free").textContent = gpu.vram_free_mib != null
    ? `余 ${Number(gpu.vram_free_mib).toLocaleString()} MiB`
    : "余 -- MiB";
  $("mon-vram-detail").textContent = gpu.vram_used_mib != null
    ? `已用 ${Number(gpu.vram_used_mib).toLocaleString()} / ${Number(gpu.vram_total_mib || 0).toLocaleString()} MiB (${gpu.vram_pct ?? "--"}%)`
    : "显存数据加载中";
  const vramCard = $("mon-card-vram");
  if (vramCard) vramCard.classList.remove("danger", "warn");

  // Card 3: RAM / Swap & CPU
  $("mon-sys-cpu-badges").textContent = `CPU ${sys.cpu_pct ?? "--"}% · IO ${sys.cpu_iowait_pct ?? 0}%`;
  $("mon-sys-ram").textContent = sys.ram
    ? `${fmtGiB(sys.ram.used_bytes)} / ${fmtGiB(sys.ram.total_bytes)} GiB (${sys.ram.pct}%)`
    : "--";
  const ccdTxt = sys.cpu_tccd1_c != null ? ` (Tccd1 ${sys.cpu_tccd1_c}°C)` : "";
  $("mon-sys-foot").textContent = `Swap ${fmtGiB(swap.used_bytes || 0)} GiB (${swap.pct ?? 0}%) · CPU ${sys.cpu_temp_c ?? "--"}°C${ccdTxt} · 负载 ${load[0]}`;
  const sysCard = $("mon-card-sys");
  if (sysCard) sysCard.classList.toggle("warn", Boolean((swap.used_bytes || 0) > (th.swap_used_warn_mib ?? 512) * 1024 ** 2));

  // Card 4: NVMe & NIC
  $("mon-io-disk-badge").textContent = `NVMe ${dk.temp_c ?? "--"}°C · ${dk.busy_pct ?? 0}%`;
  $("mon-io-net").textContent = `${net.iface || "NIC"} ↓${net.rx_mb_s ?? 0} / ↑${net.tx_mb_s ?? 0} MB/s`;
  const totalIops = Math.round((dk.read_iops || 0) + (dk.write_iops || 0));
  $("mon-io-foot").textContent = `磁盘 ${dk.read_mb_s ?? 0}/${dk.write_mb_s ?? 0} MB/s · ${totalIops} IOPS · 余 ${dk.free_bytes != null ? fmtGiB(dk.free_bytes) : "--"} GiB`;
  const ioCard = $("mon-card-io");
  if (ioCard) ioCard.classList.toggle("warn", Boolean(dk.free_bytes != null && dk.free_bytes < (th.disk_free_warn_gib ?? 50) * 1024 ** 3));

  // Live GPU compute processes
  const procsEl = $("mon-gpu-procs");
  if (procsEl) {
    const procs = gpu.processes || [];
    procsEl.innerHTML = procs.length
      ? procs.map((p) => `<span class="proc-chip"><strong>${esc(p.name)}</strong><span class="muted">PID ${p.pid}</span><strong>${Number(p.used_mib).toLocaleString()} MiB</strong></span>`).join("")
      : `<span class="muted">当前无 GPU 计算进程占用显存</span>`;
  }

  // Live CPU per-core chips
  const coresRow = $("mon-cpu-cores-row");
  const coresEl = $("mon-cpu-cores");
  if (coresRow && coresEl) {
    const cores = sys.cpu_per_core || [];
    if (!cores.length) {
      coresRow.classList.add("hidden");
    } else {
      coresRow.classList.remove("hidden");
      coresEl.innerHTML = cores.map((pct, i) => {
        const cls = pct >= 80 ? "core-chip high" : (pct >= 45 ? "core-chip mid" : "core-chip");
        return `<span class="${cls}">#${i} ${pct}%</span>`;
      }).join("");
    }
  }
}

function summarizeClientSamples(samples) {
  if (!samples || !samples.length) return { count: 0, mode_breakdown: {} };
  const maxOf = (pk, fk) => {
    const vals = samples.map((s) => s[pk] ?? s[fk]).filter((v) => v != null && Number.isFinite(Number(v))).map(Number);
    return vals.length ? Math.max(...vals) : null;
  };
  const avgOf = (k) => {
    const vals = samples.map((s) => s[k]).filter((v) => v != null && Number.isFinite(Number(v))).map(Number);
    return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
  };
  const minOf = (mk, fk) => {
    const vals = samples.map((s) => s[mk] ?? s[fk]).filter((v) => v != null && Number.isFinite(Number(v))).map(Number);
    return vals.length ? Math.min(...vals) : null;
  };
  const modes = {};
  let modeTotal = 0;
  for (const s of samples) {
    if (!s.active_mode) continue;
    modes[s.active_mode] = (modes[s.active_mode] || 0) + 1;
    modeTotal += 1;
  }
  const mode_breakdown = {};
  if (modeTotal > 0) {
    for (const [k, c] of Object.entries(modes)) mode_breakdown[k] = Number(((c / modeTotal) * 100).toFixed(1));
  }
  const round1 = (v) => (v == null ? null : Number(v.toFixed(1)));
  return {
    count: samples.length,
    gpu_temp_max_c: round1(maxOf("gpu_temp_peak_c", "gpu_temp_c")),
    gpu_temp_avg_c: round1(avgOf("gpu_temp_c")),
    gpu_power_max_w: round1(maxOf("gpu_power_peak_w", "gpu_power_w")),
    gpu_power_avg_w: round1(avgOf("gpu_power_w")),
    gpu_util_max_pct: round1(maxOf("gpu_util_peak_pct", "gpu_util_pct")),
    gpu_vram_free_min_mib: minOf("gpu_vram_free_min_mib", "gpu_vram_free_mib"),
    cpu_pct_max: round1(maxOf("cpu_pct_peak", "cpu_pct")),
    ram_used_max_gib: maxOf("ram_used_peak_gib", "ram_used_gib"),
    swap_used_max_gib: maxOf("swap_used_gib", "swap_used_gib"),
    disk_read_max_mb_s: maxOf("disk_read_peak_mb_s", "disk_read_mb_s"),
    disk_write_max_mb_s: maxOf("disk_write_peak_mb_s", "disk_write_mb_s"),
    net_rx_max_mb_s: maxOf("net_rx_peak_mb_s", "net_rx_mb_s"),
    net_tx_max_mb_s: maxOf("net_tx_peak_mb_s", "net_tx_mb_s"),
    mode_breakdown,
  };
}

function renderModeTimeline(hist, breakdown) {
  const bar = $("mon-mode-timeline");
  const leg = $("mon-mode-legend");
  if (!bar || !leg) return;
  if (!hist.length) {
    bar.innerHTML = "";
    leg.textContent = "等待采样...";
    return;
  }
  const segs = [];
  for (const s of hist) {
    const mode = s.active_mode || "unknown";
    const last = segs[segs.length - 1];
    if (last && last.mode === mode) {
      last.count += 1;
      last.endTs = s.ts;
    } else {
      segs.push({ mode, count: 1, startTs: s.ts, endTs: s.ts });
    }
  }
  const fmtT = chartRange === "3m" ? fmtClockTime : fmtDateTimeSec;
  bar.innerHTML = segs.map((seg) => {
    const pct = ((seg.count / hist.length) * 100).toFixed(2);
    const label = MODE_LABELS[seg.mode] || seg.mode || "未知";
    const title = `${label} · ${fmtT(seg.startTs)} ~ ${fmtT(seg.endTs)} (${pct}%)`;
    return `<div class="mode-seg ${esc(seg.mode)}" style="width:${pct}%" title="${esc(title)}"></div>`;
  }).join("");

  const entries = Object.entries(breakdown || {});
  leg.textContent = entries.length
    ? entries.map(([m, p]) => `${MODE_LABELS[m] || m} ${p}%`).join(" · ")
    : "暂无模式历史标记";
}

function renderMonitor() {
  const hist = chartHistory;
  const ov = latestOverview || {};
  const gpuInfo = ov.gpu || {};
  const sysInfo = ov.system || {};
  const th = ov.thresholds || {};
  const titleEl = $("monitor-title");
  if (titleEl) titleEl.textContent = `性能监控与历史遥测（${RANGE_LABELS[chartRange] || chartRange}）`;
  $("monitor-samples").textContent = `${hist.length} 个采样点`;

  const csvBtn = $("btn-mon-export-csv");
  const jsonBtn = $("btn-mon-export-json");
  if (csvBtn) {
    csvBtn.href = `/api/history/export?range=${encodeURIComponent(chartRange)}&format=csv`;
    csvBtn.download = `ai-console-telemetry-${chartRange}.csv`;
  }
  if (jsonBtn) {
    jsonBtn.href = `/api/history/export?range=${encodeURIComponent(chartRange)}&format=json`;
    jsonBtn.download = `ai-console-telemetry-${chartRange}.json`;
  }

  const tierMap = {
    "3m": "Tier1 内存实时 · 2s/点",
    "1h": "Tier2 SQLite 明细 · 15s 聚合",
    "6h": "Tier2 SQLite 明细 · 15s 聚合",
    "24h": "Tier2 SQLite 明细 · 15s 聚合",
    "7d": "Tier3 SQLite 归档 · 5m 聚合",
    "30d": "Tier3 SQLite 归档 · 5m 聚合",
  };
  if ($("mon-tier-badge")) $("mon-tier-badge").textContent = tierMap[chartRange] || chartRange;

  const showPeak = monitorShowPeak && chartRange !== "3m";
  const peakChk = $("monitor-show-peak");
  if (peakChk) peakChk.disabled = chartRange === "3m";

  const summary = chartRange === "3m"
    ? summarizeClientSamples(hist)
    : (chartSummary || summarizeClientSamples(hist));

  if ($("mon-range-summary")) {
    const parts = [];
    if (summary.gpu_temp_max_c != null) parts.push(`GPU 峰值 ${summary.gpu_temp_max_c}°C`);
    if (summary.gpu_power_max_w != null) parts.push(`功耗峰值 ${summary.gpu_power_max_w}W`);
    if (summary.gpu_vram_free_min_mib != null) parts.push(`最低可用显存 ${Math.round(summary.gpu_vram_free_min_mib)} MiB`);
    if (summary.ram_used_max_gib != null) parts.push(`RAM 峰值 ${Number(summary.ram_used_max_gib).toFixed(1)} GiB`);
    if (summary.net_rx_max_mb_s != null || summary.net_tx_max_mb_s != null) {
      parts.push(`网卡峰值 ↓${summary.net_rx_max_mb_s ?? 0} / ↑${summary.net_tx_max_mb_s ?? 0} MB/s`);
    }
    $("mon-range-summary").textContent = parts.length ? parts.join(" · ") : "等待采样汇总...";
  }

  renderModeTimeline(hist, summary.mode_breakdown);

  if (hist.length > 0) {
    const last = hist[hist.length - 1];
    $("ch-temp-now").textContent = `${last.gpu_temp_c ?? "--"}°C`;
    $("ch-pwr-now").textContent = `${last.gpu_power_w ?? "--"} W`;
    const freeTxt = last.gpu_vram_free_mib != null ? ` · 余 ${Number(last.gpu_vram_free_mib).toLocaleString()} MiB` : "";
    $("ch-vram-now").textContent = last.vram_used_mib != null
      ? `${Number(last.vram_used_mib).toLocaleString()} MiB (${last.vram_pct ?? "--"}%)${freeTxt}`
      : "--";
    $("ch-gpu-util-now").textContent = `算力 ${last.gpu_util_pct ?? "--"}% · 带宽 ${last.gpu_mem_util_pct ?? "--"}%`;
    $("ch-thermals-now").textContent = `CPU ${last.cpu_temp_c ?? "--"}°C · NVMe ${last.disk_temp_c ?? "--"}°C`;
    $("ch-cpu-util-now").textContent = `CPU ${last.cpu_pct ?? "--"}% · IO等 ${last.cpu_iowait_pct ?? 0}%`;
    $("ch-ram-now").textContent = `${last.ram_used_gib ?? "--"} GiB (${last.ram_pct ?? "--"}%)`;
    $("ch-swap-now").textContent = `${last.swap_used_gib ?? 0} GiB (${last.swap_pct ?? 0}%)`;
    $("ch-disk-now").textContent = `读 ${last.disk_read_mb_s ?? 0} / 写 ${last.disk_write_mb_s ?? 0} MB/s · Busy ${last.disk_busy_pct ?? 0}%`;
    $("ch-net-now").textContent = `下行 ${last.net_rx_mb_s ?? 0} / 上行 ${last.net_tx_mb_s ?? 0} MB/s`;
  }

  if ($("mon-grp-gpu-sum")) {
    $("mon-grp-gpu-sum").textContent = summary.gpu_temp_max_c != null
      ? `峰值 ${summary.gpu_temp_max_c}°C / ${summary.gpu_power_max_w ?? "--"}W · 算力峰值 ${summary.gpu_util_max_pct ?? "--"}%`
      : "--";
  }
  if ($("mon-grp-sys-sum")) {
    $("mon-grp-sys-sum").textContent = summary.cpu_pct_max != null
      ? `CPU 峰值 ${summary.cpu_pct_max}% · RAM 峰值 ${summary.ram_used_max_gib != null ? Number(summary.ram_used_max_gib).toFixed(1) : "--"} GiB`
      : "--";
  }
  if ($("mon-grp-io-sum")) {
    $("mon-grp-io-sum").textContent = summary.disk_read_max_mb_s != null
      ? `磁盘峰值 读${summary.disk_read_max_mb_s}/写${summary.disk_write_max_mb_s ?? 0} MB/s · 网卡 ↓${summary.net_rx_max_mb_s ?? 0}/↑${summary.net_tx_max_mb_s ?? 0}`
      : "--";
  }

  const times = hist.map((x) => x.ts);
  const vramTotal = gpuInfo.vram_total_mib || 22528;
  const pwrMax = gpuInfo.power_max_w || 280;
  const ramTotalGiB = sysInfo.ram?.total_bytes ? Math.ceil(sysInfo.ram.total_bytes / (1024 ** 3)) : 80;
  const tempWarn = th.gpu_temp_warn_c ?? 78;

  // Group 1: GPU & VRAM
  const tempSeries = [{ label: showPeak ? "均值" : "", color: "#10b981", values: hist.map((x) => x.gpu_temp_c) }];
  if (showPeak) tempSeries.push({ label: "峰值", color: "#ef4444", values: hist.map((x) => x.gpu_temp_peak_c), dashed: true });
  renderSpark("chart-temp", tempSeries, 20, 85, "#10b981", "°C", times, { thresholdY: tempWarn, thresholdLabel: `警戒 ${tempWarn}°C`, thresholdColor: "#b91c1c", thresholdLabelColor: "#b91c1c" });

  const pwrSeries = [{ label: showPeak ? "均值" : "", color: "#2563eb", values: hist.map((x) => x.gpu_power_w) }];
  if (showPeak) pwrSeries.push({ label: "峰值", color: "#60a5fa", values: hist.map((x) => x.gpu_power_peak_w), dashed: true });
  renderSpark("chart-pwr", pwrSeries, 0, pwrMax, "#2563eb", "W", times);

  const vramSeries = [
    { label: "已用", color: "#7c3aed", values: hist.map((x) => x.vram_used_mib) },
    { label: "驱动剩余", color: "#10b981", values: hist.map((x) => x.gpu_vram_free_mib) },
  ];
  if (showPeak) {
    vramSeries.push({ label: "占用峰值", color: "#a855f7", values: hist.map((x) => x.vram_used_peak_mib), dashed: true });
  }
  renderSpark("chart-vram", vramSeries, 0, vramTotal, "#7c3aed", " MiB", times);

  const gpuUtilSeries = [
    { label: "算力", color: "#ea580c", values: hist.map((x) => x.gpu_util_pct) },
    { label: "显存带宽", color: "#0284c7", values: hist.map((x) => x.gpu_mem_util_pct) },
    { label: "限频占比", color: "#dc2626", values: hist.map((x) => x.gpu_throttle_pct), dashed: true },
  ];
  renderSpark("chart-gpu-util", gpuUtilSeries, 0, 100, "#ea580c", "%", times);

  // Group 2: Host CPU, RAM, Thermals
  renderSpark("chart-thermals", [
    { label: "CPU", color: "#0ea5e9", values: hist.map((x) => x.cpu_temp_c) },
    { label: "NVMe", color: "#f59e0b", values: hist.map((x) => x.disk_temp_c) },
  ], 20, 85, "#0ea5e9", "°C", times);

  const cpuSeries = [
    { label: "CPU", color: "#0284c7", values: hist.map((x) => x.cpu_pct) },
    { label: "IO等待", color: "#f97316", values: hist.map((x) => x.cpu_iowait_pct) },
  ];
  if (showPeak) cpuSeries.push({ label: "峰值", color: "#6366f1", values: hist.map((x) => x.cpu_pct_peak), dashed: true });
  renderSpark("chart-cpu-util", cpuSeries, 0, 100, "#0284c7", "%", times);

  const ramSeries = [{ label: showPeak ? "均值" : "", color: "#0d9488", values: hist.map((x) => x.ram_used_gib) }];
  if (showPeak) ramSeries.push({ label: "峰值", color: "#14b8a6", values: hist.map((x) => x.ram_used_peak_gib), dashed: true });
  renderSpark("chart-ram", ramSeries, 0, ramTotalGiB, "#0d9488", " GiB", times);

  renderSpark("chart-swap", hist.map((x) => x.swap_used_gib), 0, 1, "#d97706", " GiB", times);

  // Group 3: Disk & Network
  const diskSeries = [
    { label: "读取", color: "#10b981", values: hist.map((x) => x.disk_read_mb_s) },
    { label: "写入", color: "#f59e0b", values: hist.map((x) => x.disk_write_mb_s) },
  ];
  if (showPeak) {
    diskSeries.push({ label: "读峰值", color: "#059669", values: hist.map((x) => x.disk_read_peak_mb_s), dashed: true });
  }
  renderSpark("chart-disk", diskSeries, 0, 10, "#10b981", " MB/s", times);

  const netSeries = [
    { label: "下行", color: "#2563eb", values: hist.map((x) => x.net_rx_mb_s) },
    { label: "上行", color: "#8b5cf6", values: hist.map((x) => x.net_tx_mb_s) },
  ];
  renderSpark("chart-net", netSeries, 0, 5, "#2563eb", " MB/s", times);

  // Group 4 + table: persisted AI workloads & events
  renderMonitorWorkloads();
}

function renderMonitorWorkloads() {
  const wd = monitorWorkloads;
  if (!wd) return;
  const st = wd.storage_stats || {};
  if ($("mon-storage-stats")) {
    $("mon-storage-stats").textContent =
      `留存库 ${fmtBytes(st.db_bytes || 0)} · 15s(${st.retention_15s_hours || 48}h): ${st.rows_15s ?? 0}点 · 5m(${st.retention_5m_days || 30}d): ${st.rows_5m ?? 0}点 · 推理 ${st.rows_inference ?? 0} / 生图 ${st.rows_comfy ?? 0} / 事件 ${st.rows_events ?? 0}`;
  }

  const infRuns = wd.inference_runs || [];
  const comfyRuns = wd.comfy_runs || [];
  const events = wd.events || [];
  if ($("wt-cnt-infer")) $("wt-cnt-infer").textContent = String(infRuns.length);
  if ($("wt-cnt-comfy")) $("wt-cnt-comfy").textContent = String(comfyRuns.length);
  if ($("wt-cnt-events")) $("wt-cnt-events").textContent = String(events.length);

  const infSum = wd.inference_summary || {};
  if ($("mon-grp-ai-sum")) {
    $("mon-grp-ai-sum").textContent = infSum.count
      ? `累计 ${infSum.count} 次 · 均值 Decode ${infSum.avg_decode_tok_s ?? "--"} tok/s · TTFT ${infSum.avg_ttft_s ?? "--"}s · 命中 ${infSum.avg_hit_rate_pct ?? "--"}%`
      : "暂无落盘推理记录";
  }

  // Chronological ascending for trend charts
  const asc = infRuns.slice().reverse();
  const infTimes = asc.map((r) => r.ts);
  if (asc.length) {
    const last = asc[asc.length - 1];
    $("ch-infer-speed-now").textContent = `${last.decode_tok_s ?? "--"} tok/s (TTFT ${last.ttft_s ?? "--"}s)`;
    $("ch-infer-eff-now").textContent = `命中 ${last.hit_rate_pct ?? "--"}% · MTP ${last.mtp_accept_pct ?? "--"}%`;
  } else {
    $("ch-infer-speed-now").textContent = "--";
    $("ch-infer-eff-now").textContent = "--";
  }
  renderSpark("chart-infer-speed", [
    { label: "Decode", color: "#2563eb", values: asc.map((r) => r.decode_tok_s) },
  ], 0, 40, "#2563eb", " tok/s", infTimes, { alwaysDate: true });
  renderSpark("chart-infer-eff", [
    { label: "专家命中", color: "#10b981", values: asc.map((r) => r.hit_rate_pct) },
    { label: "MTP接受", color: "#7c3aed", values: asc.map((r) => r.mtp_accept_pct) },
    { label: "PCIe占比", color: "#f59e0b", values: asc.map((r) => r.pcie_share_pct) },
  ], 0, 100, "#10b981", "%", infTimes, { alwaysDate: true });

  renderMonitorWorkloadTable();
}

function renderMonitorWorkloadTable() {
  const wd = monitorWorkloads;
  const table = $("mon-workload-table");
  const sumEl = $("mon-wt-summary");
  if (!table || !wd) return;

  if (monitorWorkloadTab === "inference") {
    const rows = wd.inference_runs || [];
    const s = wd.inference_summary || {};
    if (sumEl) {
      sumEl.textContent = s.count
        ? `共 ${s.count} 条 · 输出 ${(s.total_output_tokens || 0).toLocaleString()} tokens · 均速 Decode ${s.avg_decode_tok_s ?? "--"} / Prefill ${s.avg_prefill_tok_s ?? "--"} t/s · MTP ${s.avg_mtp_accept_pct ?? "--"}%`
        : "暂无该区间内的 Strata 推理记录";
    }
    if (!rows.length) {
      table.innerHTML = `<tbody><tr><td class="muted">暂无持久化 Strata 推理记录</td></tr></tbody>`;
      return;
    }
    table.innerHTML = `<thead><tr><th>时间</th><th>输入(复用)</th><th>输出</th><th>Prefill t/s</th><th>Decode t/s</th><th>TTFT</th><th>专家命中</th><th>MTP 接受</th><th>PCIe</th><th>耗时</th><th>结束</th></tr></thead><tbody>`
      + rows.map((r) => `<tr>
          <td>${esc(fmtDateTimeSec(r.ts))}</td>
          <td class="num">${r.prompt_tokens ?? 0} <span class="muted">(${r.reused_tokens ?? 0})</span></td>
          <td class="num">${r.output_tokens ?? 0}</td>
          <td class="num">${r.prefill_tok_s ?? "--"}</td>
          <td class="num"><strong>${r.decode_tok_s ?? "--"}</strong></td>
          <td class="num">${r.ttft_s != null ? r.ttft_s + "s" : "--"}</td>
          <td class="num">${r.hit_rate_pct != null ? r.hit_rate_pct + "%" : "--"}</td>
          <td class="num">${r.mtp_accept_pct != null ? r.mtp_accept_pct + "%" : "--"}</td>
          <td class="num">${r.pcie_share_pct != null ? r.pcie_share_pct + "%" : "--"}</td>
          <td class="num">${r.duration_s != null ? Number(r.duration_s).toFixed(1) + "s" : "--"}</td>
          <td>${esc(r.finish || "--")}</td>
        </tr>`).join("")
      + `</tbody>`;
    return;
  }

  if (monitorWorkloadTab === "comfy") {
    const rows = wd.comfy_runs || [];
    const s = wd.comfy_summary || {};
    if (sumEl) {
      sumEl.textContent = s.count
        ? `共 ${s.count} 个任务 · 成功 ${s.completed ?? 0} / 失败 ${s.failed ?? 0} · 平均耗时 ${s.avg_duration_s != null ? s.avg_duration_s + "s" : "--"}`
        : "暂无该区间内的 ComfyUI 生成记录";
    }
    if (!rows.length) {
      table.innerHTML = `<tbody><tr><td class="muted">暂无持久化 ComfyUI 任务记录</td></tr></tbody>`;
      return;
    }
    table.innerHTML = `<thead><tr><th>完成时间</th><th>任务 ID</th><th>状态</th><th>耗时</th><th>输出文件数</th><th>备注/错误</th></tr></thead><tbody>`
      + rows.map((r) => `<tr>
          <td>${esc(fmtDateTimeSec(r.ts))}</td>
          <td class="mono" title="${esc(r.job_id)}">${esc(String(r.job_id || "").slice(0, 14))}</td>
          <td>${statusTag(r.status)}</td>
          <td class="num">${r.duration_s != null ? fmtDuration(r.duration_s) : "--"}</td>
          <td class="num">${r.outputs_count ?? 0}</td>
          <td class="muted">${esc(r.error_msg || "--")}</td>
        </tr>`).join("")
      + `</tbody>`;
    return;
  }

  const events = wd.events || [];
  if (sumEl) sumEl.textContent = `保留最近 30 天内模式切换与硬件告警（共 ${events.length} 条）`;
  if (!events.length) {
    table.innerHTML = `<tbody><tr><td class="muted">暂无模式切换或硬件告警事件</td></tr></tbody>`;
    return;
  }
  const kindLabel = { mode: "模式切换", alert: "硬件告警", console: "控制台操作" };
  table.innerHTML = `<thead><tr><th>时间</th><th>类型</th><th>运行模式</th><th>事件</th><th>详情</th></tr></thead><tbody>`
    + events.map((e) => `<tr>
        <td>${esc(fmtDateTimeSec(e.ts))}</td>
        <td><span class="mini-badge ${e.kind === "alert" ? "warn" : "neutral"}">${esc(kindLabel[e.kind] || e.kind)}</span></td>
        <td>${esc(MODE_LABELS[e.mode] || e.mode || "--")}</td>
        <td><strong>${esc(e.title)}</strong></td>
        <td class="muted">${esc(e.detail || "--")}</td>
      </tr>`).join("")
    + `</tbody>`;
}

async function loadMonitorWorkloads(range = chartRange) {
  try {
    const r = await fetch(`/api/monitor/workloads?range=${encodeURIComponent(range)}&limit=100`);
    if (!r.ok) return;
    const d = await r.json();
    if (d && d.ok) {
      monitorWorkloads = d;
      lastWorkloadsFetch = Date.now();
      if (currentTab === "monitor") renderMonitorWorkloads();
    }
  } catch {
    // ignore transient error
  }
}

async function loadRangeHistory(range) {
  chartRange = range;
  document.querySelectorAll("#monitor-range-group [data-range]").forEach((b) => {
    b.classList.toggle("active", b.dataset.range === range);
  });
  if (range === "3m") {
    chartSummary = null;
    if (latestOverview && Array.isArray(latestOverview.history)) {
      chartHistory = latestOverview.history.slice(-90);
    } else {
      try {
        const r = await fetch("/api/history?range=3m");
        if (r.ok) {
          const d = await r.json();
          chartHistory = d.samples || [];
          chartSummary = d.summary || null;
        }
      } catch {
        // fallback to existing chartHistory
      }
    }
    chartRangeStale = false;
    lastRangeFetch = Date.now();
    loadMonitorWorkloads("3m");
    if (currentTab === "monitor") renderMonitor();
    return;
  }
  try {
    const [r] = await Promise.all([
      fetch(`/api/history?range=${encodeURIComponent(range)}`),
      loadMonitorWorkloads(range),
    ]);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const d = await r.json();
    if (chartRange !== range) return;
    chartHistory = d.samples || [];
    chartSummary = d.summary || null;
    chartRangeStale = false;
    lastRangeFetch = Date.now();
    if (currentTab === "monitor") renderMonitor();
  } catch (err) {
    toast(`历史曲线加载失败: ${err.message}`, "error");
  }
}

function maybeRefreshRangeHistory() {
  if (currentTab !== "monitor") return;
  const now = Date.now();
  if (chartRange === "3m") {
    if (now - lastWorkloadsFetch > 15000) loadMonitorWorkloads("3m");
    return;
  }
  if (!chartRangeStale) return;
  if (now - lastRangeFetch > 15000) loadRangeHistory(chartRange);
}

// ---------------------------------------------------------------------------
// Strata tuning & live inference dashboard
// ---------------------------------------------------------------------------
function updateStrataSection(data) {
  const strata = data.strata || {};
  const reachable = Boolean(strata.reachable);
  const disableWrite = readonlyMode || !reachable;
  ["btn-strata-save", "btn-strata-save-restart", "btn-strata-unload", "btn-strata-load"].forEach((id) => {
    const el = $(id);
    if (el) el.disabled = disableWrite;
  });
  const refreshBtn = $("btn-strata-refresh");
  if (refreshBtn) refreshBtn.disabled = !reachable;
  const pgBtn = $("btn-pg-run");
  if (pgBtn) pgBtn.disabled = !(reachable && Boolean(strata.loaded));

  renderStrataOverview(strata, data);
  if (!reachable) {
    strataConfig = null;
    const form = $("strata-config-form");
    if (form) form.innerHTML = `<div class="muted">Strata 对话模型未运行，请在「调度总览」切换至 Strata 服务后加载与调整运行参数</div>`;
    $("strata-hint").textContent = isLlmMode(data.active_mode) ? "Strata 正在启动或尚未就绪..." : "当前未运行 Strata 对话服务";
    return;
  }
  if (!strataConfig) loadStrataConfig();
}

function renderStrataOverview(strata, data) {
  const banner = $("strata-live-banner");
  if (!strata || !strata.reachable) {
    banner.className = "strata-live-banner";
    banner.textContent = isLlmMode(data.active_mode)
      ? "Strata 服务尚未就绪 / 正在加载..."
      : "Strata 对话模型未运行（在「调度总览」切换至 Strata 服务后可查看调优与实时推理）";
    $("strata-engine-info").innerHTML = "";
    $("strata-live-info").textContent = "--";
    $("strata-recent-table").innerHTML = "";
    $("btn-strata-recommend").style.display = "none";
    return;
  }
  const live = strata.live || {};
  const eng = strata.engine || {};
  const activeNow = Boolean(live.state && live.state !== "idle");
  banner.className = "strata-live-banner" + (activeNow ? " active" : "");
  if (activeNow) {
    const gen = live.generated != null ? `${live.generated}/${live.max_tokens ?? "?"}` : "读取 Prompt 中";
    banner.innerHTML = `<span class="summary-item"><span class="summary-dot"></span><span>正在推理（${esc(live.state)}${live.phase ? " · " + esc(live.phase) : ""}） · 已生成 ${esc(gen)} tokens · 速度 ${esc(String(live.tok_s ?? "--"))} tok/s · 已用时 ${esc(String(live.elapsed_s ?? "--"))}s · 排队 ${live.queued ?? 0}</span></span>`;
  } else {
    banner.innerHTML = `<span class="summary-item"><span class="summary-dot idle"></span><span>Strata 空闲（${esc(strata.model_id || MODE_LABELS[data.active_mode] || "LLM")} · 模型${strata.loaded ? "已加载" : "未加载"}） · 排队 ${live.queued ?? 0} · 投机解码 ${esc(eng.drafting || "--")}</span></span>`;
  }
  const liveParts = [];
  if (live.prompt_read != null && live.prompt_total != null) liveParts.push(`Prompt 读取 ${live.prompt_read}/${live.prompt_total}`);
  if (live.generated != null) liveParts.push(`已生成 ${live.generated}/${live.max_tokens ?? "?"} tokens`);
  if (live.tok_s != null) liveParts.push(`当前 ${live.tok_s} tok/s`);
  if (live.tok_s_mean != null) liveParts.push(`均值 ${live.tok_s_mean} tok/s`);
  if (live.elapsed_s != null) liveParts.push(`耗时 ${live.elapsed_s}s`);
  if (live.reused != null) liveParts.push(`复用 ${live.reused} tokens`);
  liveParts.push(`排队 ${live.queued ?? 0}`);
  $("strata-live-info").textContent = liveParts.join(" · ");

  const isMoe = eng.expert_slots != null || eng.experts != null;
  const fallbackArch = latestOverview?.active_mode === "nemochonk"
    ? "nemochonk (95B-A7B MoE Hybrid)"
    : "muse-glimmer (Dense 30B)";
  const kv = isMoe
    ? [
        ["专家缓存槽位", `${eng.expert_slots ?? "--"} / ${eng.experts ?? "--"}`],
        ["专家缓存占用", eng.expert_cache_mib != null ? `${eng.expert_cache_mib} MiB` : "--"],
        ["引擎可用显存", eng.vram_free_mib != null ? `${eng.vram_free_mib} MiB` : "--"],
        ["会话缓存", eng.conversation_cache_mib != null ? `${eng.conversation_cache_mib} MiB` : "--"],
        ["会话缓存槽位", eng.conversation_cache_slots ?? "--"],
        ["PCIe 回退比例", eng.pcie_frac ?? "--"],
        ["投机解码", eng.drafting ?? "--"],
        ["KV Cache", eng.kv ?? strata.kv_type ?? "--"],
      ]
    : [
        ["模型架构", eng.arch || fallbackArch],
        ["最大上下文", strata.max_context != null ? `${Math.round(strata.max_context / 1024)}K` : "--"],
        ["多模态视觉", strata.images_supported ? `已启用 (${String(strata.vision_device || "CPU").toUpperCase()})` : "未启用"],
        ["引擎版本", strata.engine_version || "--"],
        ["投机解码", eng.drafting ?? (strata.mtp_spec ? `spec ${strata.mtp_spec}` : "--")],
        ["KV Cache", eng.kv ?? strata.kv_type ?? "--"],
      ];
  $("strata-engine-info").innerHTML = kv.map(([k, v]) =>
    `<div class="kv-item"><div class="kv-k">${esc(k)}</div><div class="kv-v">${esc(String(v))}</div></div>`
  ).join("");
  renderStrataRecent(strata.recent_requests || []);

  // Low-VRAM headroom is informational only (logged by the backend, shown as a
  // neutral number in the KPI card); never nag with an automatic CTA button.
  $("btn-strata-recommend").style.display = "none";
}

function renderStrataRecent(list) {
  const table = $("strata-recent-table");
  if (!list.length) {
    table.innerHTML = `<tbody><tr><td class="muted">暂无近期推理记录</td></tr></tbody>`;
    return;
  }
  const rows = list.map((r) => `<tr>
    <td>${esc(fmtClockTime(r.time))}</td>
    <td class="num">${r.prompt_tokens ?? "--"} <span class="muted">(${r.reused_tokens ?? 0})</span></td>
    <td class="num">${r.output_tokens ?? "--"}</td>
    <td class="num">${r.prefill_tok_s ?? "--"}</td>
    <td class="num">${r.decode_tok_s ?? "--"}</td>
    <td class="num">${r.ttft_s != null ? r.ttft_s + "s" : "--"}</td>
    <td class="num">${r.hit_rate_pct != null ? r.hit_rate_pct + "%" : "--"}</td>
    <td class="num">${r.mtp_accept_pct != null ? r.mtp_accept_pct + "%" : "--"}</td>
    <td class="num">${r.pcie_share_pct != null ? r.pcie_share_pct + "%" : "--"}</td>
    <td>${esc(r.finish || "--")}</td>
  </tr>`).join("");
  table.innerHTML = `<thead><tr><th>时间</th><th>输入(缓存)</th><th>输出</th><th>Prefill t/s</th><th>Decode t/s</th><th>TTFT</th><th>专家命中</th><th>MTP 接受</th><th>PCIe</th><th>结束</th></tr></thead><tbody>${rows}</tbody>`;
}

async function loadStrataConfig(force = false) {
  if (!force && strataConfig) return;
  if (!force && strataConfigPromise) return strataConfigPromise;
  const task = (async () => {
    try {
      const r = await fetch("/api/strata/config");
      const d = await r.json();
      if (!r.ok || !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
      strataConfig = d;
      renderStrataForm();
      $("strata-hint").textContent = "参数已加载（修改后需重启 Strata 生效）";
    } catch (err) {
      $("strata-hint").textContent = `参数加载失败: ${err.message}`;
    } finally {
      if (strataConfigPromise === task) strataConfigPromise = null;
    }
  })();
  strataConfigPromise = task;
  return task;
}

function renderStrataForm() {
  const form = $("strata-config-form");
  const keys = strataConfig?.keys || [];
  strataFormInitial = {};
  if (!keys.length) {
    form.innerHTML = `<div class="muted">当前无可调参数</div>`;
    return;
  }
  form.innerHTML = keys.map((k) => {
    strataFormInitial[k.key] = k.value;
    const val = k.value == null ? "" : String(k.value);
    let ctl = "";
    if (k.kind === "bool") {
      ctl = `<select data-strata-key="${esc(k.key)}" data-strata-kind="bool">
        <option value="" ${val === "" ? "selected" : ""}>默认</option>
        <option value="true" ${val === "true" ? "selected" : ""}>开启 (true)</option>
        <option value="false" ${val === "false" ? "selected" : ""}>关闭 (false)</option>
      </select>`;
    } else if (k.kind === "enum") {
      const opts = (k.choices || []).map((c) => `<option value="${esc(c)}" ${val === String(c) ? "selected" : ""}>${esc(c)}</option>`).join("");
      ctl = `<select data-strata-key="${esc(k.key)}" data-strata-kind="enum"><option value="" ${val === "" ? "selected" : ""}>默认</option>${opts}</select>`;
    } else if (k.kind === "number") {
      ctl = `<input type="number" step="any" data-strata-key="${esc(k.key)}" data-strata-kind="number" value="${esc(val)}" placeholder="默认" />`;
    } else {
      ctl = `<input type="text" data-strata-key="${esc(k.key)}" data-strata-kind="string" value="${esc(val)}" placeholder="默认" />`;
    }
    return `<div class="strata-field" title="${esc(k.help || "")}">
      <label>${esc(k.key)}</label>${ctl}
      <span class="field-help">${esc(k.help || "")}</span>
    </div>`;
  }).join("");
}

function collectStrataChanges() {
  const changes = {};
  document.querySelectorAll("#strata-config-form [data-strata-key]").forEach((el) => {
    const key = el.dataset.strataKey;
    const kind = el.dataset.strataKind;
    const raw = el.value.trim();
    let val;
    if (raw === "") val = null;
    else if (kind === "number") {
      val = Number(raw);
      if (!Number.isFinite(val)) {
        throw new Error(`参数 ${key} 需要有效数字`);
      }
    }
    else if (kind === "bool") val = raw === "true";
    else val = raw;
    const orig = Object.prototype.hasOwnProperty.call(strataFormInitial, key) ? strataFormInitial[key] : null;
    const same = (orig === null || orig === undefined) ? (val === null) : (String(orig) === String(val));
    if (!same) changes[key] = val;
  });
  return changes;
}

async function saveStrataConfig(restart = false) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用参数修改", "error");
    return;
  }
  let changes;
  try {
    changes = collectStrataChanges();
  } catch (err) {
    toast(err.message, "error");
    return;
  }
  if (!Object.keys(changes).length) {
    toast("没有修改任何参数", "info");
    return;
  }
  try {
    const r = await fetch("/api/strata/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ set: changes }),
    });
    const d = await r.json();
    if (!r.ok || !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
    toast(d.hint || "配置已保存", "ok");
    $("strata-hint").textContent = d.hint || "配置已保存";
    strataConfig = null;
    await loadStrataConfig(true);
    if (restart && d.restart_required) {
      const activeTarget = isLlmMode(latestOverview?.active_mode) ? latestOverview.active_mode : "qwen4";
      doSwitch("restart", activeTarget);
    }
  } catch (err) {
    toast(`保存 Strata 配置失败: ${err.message}`, "error");
  }
}

async function applyStrataRecommend() {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用参数修改", "error");
    return;
  }
  try {
    const r = await fetch("/api/strata/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ set: { vram_reserve_mib: 576 } }),
    });
    const d = await r.json();
    if (!r.ok || !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
    toast("已将 vram_reserve_mib 设为 576，重启 Strata 后生效", "ok");
    strataConfig = null;
    await loadStrataConfig(true);
    const activeTarget = isLlmMode(latestOverview?.active_mode) ? latestOverview.active_mode : "qwen4";
    doSwitch("restart", activeTarget);
  } catch (err) {
    toast(`一键调优失败: ${err.message}`, "error");
  }
}

async function strataVramAction(action) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用模型卸载/加载", "error");
    return;
  }
  try {
    const r = await fetch("/api/strata/vram", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    });
    const d = await r.json();
    if (!r.ok || !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
    toast(d.hint || `已执行 ${action}`, "ok");
    fetchOverviewOnce();
  } catch (err) {
    toast(`Strata ${action} 失败: ${err.message}`, "error");
  }
}

// ---------------------------------------------------------------------------
// ComfyUI queue / jobs / progress
// ---------------------------------------------------------------------------
function updateComfySection(data) {
  const comfy = data.comfyui || {};
  const reachable = Boolean(comfy.reachable);
  const disableCtrl = readonlyMode || !reachable;
  if ($("btn-comfy-interrupt")) $("btn-comfy-interrupt").disabled = disableCtrl;
  if ($("btn-comfy-clear")) $("btn-comfy-clear").disabled = disableCtrl;
  renderComfyProgress(comfy);
  if (reachable) {
    refreshComfyJobs();
  } else {
    comfyJobsData = {
      reachable: false,
      queue_running: 0,
      queue_pending: 0,
      current_job: null,
      jobs: [],
    };
    renderComfyJobs();
  }
  loadOverviewRecentOutputs(false);
}

async function loadOverviewRecentOutputs(force = false) {
  const grid = $("ov-comfy-thumbs");
  if (!grid) return;
  const now = Date.now();
  if (!force && now - lastOvThumbsFetch < 10000 && ovRecentOutputs.length) {
    renderOverviewThumbs();
    return;
  }
  lastOvThumbsFetch = now;
  try {
    const r = await fetch("/api/assets?scope=output");
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const d = await r.json();
    const items = (d.items || []).filter((it) => it.media_type === "image" || it.media_type === "video");
    ovRecentOutputs = items.slice(0, 3);
    renderOverviewThumbs(d.counts?.output ?? items.length);
  } catch {
    renderOverviewThumbs();
  }
}

function renderOverviewThumbs(totalCount = null) {
  const grid = $("ov-comfy-thumbs");
  const meta = $("ov-thumbs-meta");
  if (!grid) return;
  if (meta) {
    meta.textContent = totalCount != null ? `共 ${totalCount} 项输出` : (ovRecentOutputs.length ? `最近 ${ovRecentOutputs.length} 项` : "暂无输出");
  }
  if (!ovRecentOutputs.length) {
    grid.innerHTML = `<div class="ov-thumbs-empty">暂无已生成输出，ComfyUI 出图后将显示最近 3 项缩略图</div>`;
    return;
  }
  grid.innerHTML = ovRecentOutputs.map((it, idx) => {
    const inner = it.media_type === "video"
      ? `<div class="ov-thumb-video">${PLAY_ICON_SVG}<span>${esc(it.name)}</span></div>`
      : `<img src="${esc(it.preview_url)}" alt="${esc(it.name)}" /><div class="ov-thumb-caption mono">${esc(it.name)}</div>`;
    return `<button type="button" class="ov-thumb-item" data-ov-thumb="${idx}" title="点击预览 ${esc(it.path)}">${inner}</button>`;
  }).join("");
}

function renderComfyProgress(comfy) {
  const ws = comfy.ws || {};
  const progress = ws.progress || {};
  if (progress.pct != null) {
    $("comfy-progress-bar").style.width = `${Math.max(0, Math.min(100, progress.pct))}%`;
    $("comfy-progress-detail").textContent = `节点 ${progress.node ?? "--"} · 步数 ${progress.value ?? "--"} / ${progress.max ?? "--"} · 进度 ${progress.pct}%`;
  } else if (comfy.queue_running > 0) {
    $("comfy-progress-bar").style.width = "0%";
    $("comfy-progress-detail").textContent = "任务执行中（等待节点级进度事件）";
  } else {
    $("comfy-progress-bar").style.width = "0%";
    $("comfy-progress-detail").textContent = "当前无执行中的任务";
  }
}

async function refreshComfyJobs(force = false) {
  const now = Date.now();
  if (!force && now - lastComfyJobsFetch < 4000) return;
  lastComfyJobsFetch = now;
  try {
    const r = await fetch("/api/comfyui/jobs?limit=15");
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    comfyJobsData = await r.json();
    renderComfyJobs();
    if (force) loadOverviewRecentOutputs(true);
  } catch {
    // keep last data; transient failure
  }
}

function fmtDuration(sec) {
  if (sec == null || Number.isNaN(Number(sec))) return "";
  const s = Number(sec);
  if (s >= 60) return `${Math.floor(s / 60)}分${Math.round(s % 60)}秒`;
  return `${s.toFixed(1)}s`;
}

function statusTag(status) {
  const label = { in_progress: "运行中", running: "运行中", pending: "排队中", completed: "已完成", failed: "失败", cancelled: "已取消" }[status] || status || "--";
  return `<span class="status-tag ${esc(status || "")}">${esc(label)}</span>`;
}

function renderComfyJobs() {
  const d = comfyJobsData;
  if (!d) return;
  $("comfy-queue-counts").textContent = `运行 ${d.queue_running ?? 0} · 排队 ${d.queue_pending ?? 0}`;
  const current = d.current_job || null;
  const ws = d.ws || (latestOverview?.comfyui?.ws) || {};
  const progress = (current && current.progress) || (ws.progress && (!current || ws.progress.prompt_id === current.id) ? ws.progress : null);
  if (current) {
    $("comfy-current-status").textContent = `正在执行: ${String(current.id || "").slice(0, 8)}...`;
    if (progress && progress.pct != null) {
      $("comfy-progress-bar").style.width = `${Math.max(0, Math.min(100, progress.pct))}%`;
      $("comfy-progress-detail").textContent = `节点 ${progress.node ?? "--"} · 步数 ${progress.value ?? "--"} / ${progress.max ?? "--"} · 进度 ${progress.pct}%`;
    } else {
      $("comfy-progress-detail").textContent = `任务 ${current.id} 执行中（未收到节点级进度事件；由 ComfyUI WebUI 提交的任务事件仅单播给提交端）`;
    }
  } else {
    $("comfy-current-status").textContent = d.reachable ? "队列空闲" : "ComfyUI 未运行";
    $("comfy-progress-bar").style.width = "0%";
    $("comfy-progress-detail").textContent = d.reachable ? "当前无执行中的任务" : "ComfyUI 服务未启动";
  }
  const jobs = d.jobs || [];
  const jobsWrap = $("ov-jobs-wrap");
  const table = $("comfy-jobs-table");
  const emptyJobs = $("ov-jobs-empty");
  if (jobsWrap) jobsWrap.classList.remove("hidden");
  if (emptyJobs) emptyJobs.classList.toggle("hidden", jobs.length > 0);
  if (!jobs.length) {
    table.innerHTML = "";
    return;
  }
  const rows = jobs.map((j) => {
    let dur = "";
    if (j.execution_start_time && j.execution_end_time) dur = fmtDuration((j.execution_end_time - j.execution_start_time) / 1000);
    else if (j.execution_duration != null) dur = fmtDuration(j.execution_duration);
    const cancelBtn = (j.status === "pending" || j.status === "in_progress")
      ? `<button class="btn-ghost" data-comfy-cancel="${esc(j.id)}">取消</button>`
      : "";
    return `<tr>
      <td class="mono" title="${esc(j.id || "")}">${esc(String(j.id || "").slice(0, 8))}...</td>
      <td>${statusTag(j.status)}</td>
      <td>${esc(fmtClockTime((j.create_time || 0) / 1000))}</td>
      <td class="num">${esc(dur || "--")}</td>
      <td class="num">${j.outputs_count ?? 0}</td>
      <td>${cancelBtn}</td>
    </tr>`;
  }).join("");
  table.innerHTML = `<thead><tr><th>任务 ID</th><th>状态</th><th>创建时间</th><th>耗时</th><th>输出</th><th>操作</th></tr></thead><tbody>${rows}</tbody>`;
}

async function comfyAction(path, desc, body = {}) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用任务控制", "error");
    return;
  }
  try {
    const r = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const d = await r.json();
    if (!r.ok || !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
    toast(desc, "ok");
    lastComfyJobsFetch = 0;
    refreshComfyJobs(true);
    fetchOverviewOnce();
  } catch (err) {
    toast(`${desc}失败: ${err.message}`, "error");
  }
}

function describeBusyTasks() {
  const strata = latestOverview?.strata || {};
  const comfy = latestOverview?.comfyui || {};
  const parts = [];
  if (strata.live_state && strata.live_state !== "idle") {
    parts.push(`Strata 推理任务进行中 (${strata.live_state}${strata.live_tok_s ? ` · ${strata.live_tok_s} tok/s` : ""})`);
  }
  if (comfy.queue_running > 0) parts.push(`ComfyUI 正在生成 (${comfy.queue_running} 任务)`);
  if (comfy.queue_pending > 0) parts.push(`ComfyUI 排队中 (${comfy.queue_pending} 任务)`);
  return parts;
}

function doSwitch(target, service = null) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用切换/重启操作", "error");
    return;
  }
  if (target !== "restart" && latestOverview?.active_mode === target) {
    toast("当前已经是该模式", "info");
    return;
  }
  const labels = {
    comfyui: "ComfyUI 生图与视频模式",
    qwen4: "Strata Qwen4 对话模式",
    glimmer: "Strata Glimmer 1.5 30B 对话模式",
    nemochonk: "Strata NemoChonk 95B 推理模式",
    stop: "全部停止",
    restart: "重启当前服务",
  };
  const serviceNames = {
    qwen4: "Qwen4 (Strata)",
    glimmer: "Glimmer 1.5 30B (Strata)",
    nemochonk: "NemoChonk 95B (Strata)",
    comfyui: "ComfyUI",
  };

  const busyParts = describeBusyTasks();
  const needConfirm = target === "stop" || target === "restart" || busyParts.length > 0;
  if (!needConfirm) {
    doSwitchForce(target, service);
    return;
  }

  let title = "确认切换模式";
  let desc = `将切换至 ${labels[target] || target}。`;
  if (target === "restart") {
    title = "确认重启服务";
    desc = `将重启 ${serviceNames[service] || service || "当前"} 服务，重启期间该服务不可用。`;
  } else if (target === "stop") {
    title = "确认停止全部服务";
    desc = "将停止 Strata 与 ComfyUI 并释放全部显存。";
  }
  if (busyParts.length > 0) {
    desc += `\n注意：当前有推理/生图任务正在运行（${busyParts.join("；")}），切换将立即中断这些任务。`;
  }
  showConfirm({
    title,
    desc,
    okLabel: "确认执行",
    onOk: () => doSwitchForce(target, service),
  });
}

async function doSwitchForce(target, service) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用切换/重启操作", "error");
    return;
  }
  const serviceNames = { qwen4: "Qwen4", glimmer: "Glimmer", nemochonk: "NemoChonk", comfyui: "ComfyUI" };
  $("transition-banner").classList.remove("hidden");
  $("transition-text").textContent = target === "restart"
    ? `正在重启 ${serviceNames[service] || service || "当前"} 服务...`
    : `正在切换至 ${MODE_LABELS[target] || target}...`;
  document.querySelectorAll("#mode-cards .mode-card").forEach((c) => c.classList.add("disabled"));
  $("btn-stop-all").disabled = true;

  try {
    const res = await fetch("/api/mode", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(service ? { target, service } : { target }),
    });
    const body = await res.json();
    if (!res.ok || !body.ok) {
      throw new Error(body.error || `HTTP ${res.status}`);
    }
    if (body.overview) renderOverview(body.overview);
    toast(body.detail || "切换完成", "ok");
    setTimeout(() => { loadPresets(true); fetchOverviewOnce(); }, 1200);
  } catch (err) {
    toast(`切换失败: ${err.message}`, "error");
    fetchOverviewOnce();
  }
}

async function fetchOverviewOnce() {
  try {
    const r = await fetch("/api/overview");
    if (r.ok) {
      const data = await r.json();
      if (Array.isArray(data.history)) {
        ovHistory = data.history.slice(-90);
        if (chartRange === "3m") chartHistory = ovHistory.slice();
      }
      renderOverview(data);
    }
  } catch {
    // ignore transient poll error
  }
}

async function loadLogs() {
  const unit = $("log-unit").value;
  const lines = $("log-lines") ? $("log-lines").value : "200";
  const q = $("log-search").value.trim();
  try {
    const r = await fetch(`/api/logs?unit=${encodeURIComponent(unit)}&lines=${encodeURIComponent(lines)}&q=${encodeURIComponent(q)}`);
    const data = await r.json();
    const pre = $("log-output");
    const stick = logStickBottom;
    const text = (data.lines && data.lines.length) ? data.lines.join("\n") : "(暂无匹配日志)";
    pre.innerHTML = highlightLogText(text);
    if (stick) pre.scrollTop = pre.scrollHeight;
    syncLogBottomButton();
  } catch (err) {
    $("log-output").textContent = `日志加载失败: ${err.message}`;
  }
}

function isLogNearBottom() {
  const pre = $("log-output");
  return pre.scrollHeight - pre.scrollTop - pre.clientHeight < 40;
}

function syncLogBottomButton() {
  const btn = $("btn-log-bottom");
  if (!btn) return;
  btn.classList.toggle("hidden", logStickBottom || isLogNearBottom());
}

function scrollLogsToBottom() {
  const pre = $("log-output");
  logStickBottom = true;
  pre.scrollTop = pre.scrollHeight;
  syncLogBottomButton();
}

async function loadInventory() {
  try {
    const r = await fetch("/api/inventory");
    const d = await r.json();
    const eng = d.strata_engine || {};
    $("inv-engine-info").textContent = `引擎 ${eng.version || "0.1.94"} · CUDA ${eng.cuda || "13.0"} · 架构 ${eng.archs || "75+"}`;
    $("inv-wf-info").textContent = `模型文件: ${(d.comfyui_files || []).length} 个 · 最近输出: ${(d.recent_outputs || []).length} 项`;

    $("inv-qwen4-list").innerHTML = (d.qwen4_files || []).map((f) => `
      <div class="inv-row">
        <div>
          <div class="inv-name">${esc(f.name)}</div>
          <div class="inv-role">${esc(f.role)}${f.notes ? " · " + esc(f.notes) : ""}</div>
        </div>
        <div class="inv-size">${esc(fmtBytes(f.size_bytes))}</div>
      </div>
    `).join("") || `<div class="muted">未检测到 Strata 模型文件</div>`;

    $("inv-comfy-list").innerHTML = (d.comfyui_files || []).map((f) => `
      <div class="inv-row">
        <div>
          <div class="inv-name">${esc(f.name)}</div>
          <div class="inv-role">${esc(f.role)}${f.notes ? " · " + esc(f.notes) : ""}</div>
        </div>
        <div class="inv-size">${esc(fmtBytes(f.size_bytes))}</div>
      </div>
    `).join("") || `<div class="muted">未检测到 ComfyUI 模型文件</div>`;

    const areas = d.area_totals || {};
    const areaEntries = Object.entries(areas);
    const areaTotal = areaEntries.reduce((acc, [, v]) => acc + v, 0);
    $("inv-area-totals").innerHTML = areaEntries.length
      ? areaEntries.map(([k, v]) => `
          <div class="inv-row">
            <div><div class="inv-name">${esc(k)}/</div></div>
            <div class="inv-size">${esc(fmtBytes(v))}</div>
          </div>`).join("")
        + `<div class="inv-row"><div><div class="inv-name"><strong>合计</strong></div></div><div class="inv-size"><strong>${esc(fmtBytes(areaTotal))}</strong></div></div>`
      : `<div class="muted">无模型区域数据</div>`;
  } catch (err) {
    toast(`资产加载失败: ${err.message}`, "error");
  }
}

// ---------------------------------------------------------------------------
// ComfyUI workflows list & quick inline rename
// ---------------------------------------------------------------------------
function renderWorkflowsList() {
  const listEl = $("wf-list");
  if (!listEl) return;
  if (!workflowItems.length) {
    listEl.innerHTML = `<div class="muted">当前目录下暂无匹配的工作流 JSON 文件</div>`;
    return;
  }
  listEl.innerHTML = workflowItems.map((wf) => {
    const editing = editingWorkflowPath === wf.path;
    const nodeTxt = wf.node_count != null ? `${wf.node_count} 节点` : "JSON";
    const folderTxt = wf.folder ? `<span class="mini-badge neutral">${esc(wf.folder)}</span>` : "";
    if (editing) {
      return `
        <div class="wf-row" data-wf-row="${esc(wf.path)}">
          <div class="wf-rename-wrap">
            ${folderTxt}
            <input type="text" class="input-ctl mono wf-rename-input" data-wf-input="${esc(wf.path)}" value="${esc(wf.stem)}" aria-label="输入新工作流名称" />
            <span class="wf-ext-pill">.json</span>
          </div>
          <div class="wf-actions">
            <button class="btn-primary" data-wf-save="${esc(wf.path)}">保存</button>
            <button class="btn-ghost" data-wf-cancel="1">取消</button>
          </div>
        </div>`;
    }
    return `
      <div class="wf-row" data-wf-row="${esc(wf.path)}">
        <div class="wf-main">
          <div class="wf-name mono">${esc(wf.path)}</div>
          <div class="wf-meta">
            <span>${esc(nodeTxt)}</span>
            <span>${esc(fmtBytes(wf.size_bytes))}</span>
            <span>更新于 ${esc(fmtDateTime(wf.mtime))}</span>
          </div>
        </div>
        <div class="wf-actions">
          <button class="btn-ghost" data-wf-edit="${esc(wf.path)}">${readonlyMode ? "查看" : "编辑"}</button>
          <a class="btn-ghost" href="${esc(wf.download_url)}" download="${esc(wf.name)}">下载</a>
          <button class="btn-ghost" data-wf-rename="${esc(wf.path)}" ${readonlyMode ? "disabled" : ""}>改名</button>
          <button class="btn-danger-outline" data-wf-delete="${esc(wf.path)}" ${readonlyMode ? "disabled" : ""}>删除</button>
        </div>
      </div>`;
  }).join("");
  if (editingWorkflowPath) {
    const input = listEl.querySelector(`[data-wf-input]`);
    if (input) {
      input.focus();
      input.select();
    }
  }
}

async function loadWorkflows() {
  const seq = ++workflowReqSeq;
  const q = $("wf-search") ? $("wf-search").value.trim() : "";
  try {
    const res = await fetch(`/api/workflows?q=${encodeURIComponent(q)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    if (seq !== workflowReqSeq) return;
    workflowItems = data.items || [];
    $("wf-summary").textContent = `共 ${data.count ?? workflowItems.length} 个工作流 · ${fmtBytes(data.total_bytes || 0)}`;
    if (editingWorkflowPath && !workflowItems.some((w) => w.path === editingWorkflowPath)) {
      editingWorkflowPath = null;
    }
    renderWorkflowsList();
  } catch (err) {
    toast(`工作流列表加载失败: ${err.message}`, "error");
  }
}

function startWorkflowRename(path) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用改名", "error");
    return;
  }
  editingWorkflowPath = path;
  renderWorkflowsList();
}

function cancelWorkflowRename() {
  editingWorkflowPath = null;
  renderWorkflowsList();
}

async function submitWorkflowRename(oldPath, rawName) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用改名", "error");
    return;
  }
  const newName = String(rawName || "").trim();
  if (!newName) {
    toast("新文件名不能为空", "error");
    return;
  }
  try {
    const res = await fetch("/api/workflows/rename", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ old_path: oldPath, new_name: newName }),
    });
    const d = await res.json();
    if (!res.ok || !d.ok) throw new Error(d.error || `HTTP ${res.status}`);
    editingWorkflowPath = null;
    toast(d.unchanged ? "文件名未变化" : `已重命名为 ${d.new_path}`, d.unchanged ? "info" : "ok");
    await loadWorkflows();
  } catch (err) {
    toast(`重命名失败: ${err.message}`, "error");
  }
}

async function uploadWorkflowFiles(fileList) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用上传工作流", "error");
    return;
  }
  const files = Array.from(fileList || []);
  if (!files.length) return;
  const subdir = $("wf-upload-subdir") ? $("wf-upload-subdir").value.trim() : "";
  const status = $("wf-upload-status");
  let okCount = 0;
  const errors = [];
  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    if (status) status.textContent = `上传中 ${i + 1}/${files.length}: ${f.name}`;
    if (f.size > 16 * 1024 * 1024) {
      errors.push(`${f.name}: 超过 16 MiB`);
      continue;
    }
    const fd = new FormData();
    fd.append("file", f, f.name);
    if (subdir) fd.append("subdir", subdir);
    try {
      const res = await fetch("/api/workflows/upload", { method: "POST", body: fd });
      const body = await res.json();
      if (!res.ok || !body.ok) throw new Error(body.error || `HTTP ${res.status}`);
      okCount++;
    } catch (err) {
      errors.push(`${f.name}: ${err.message}`);
    }
  }
  if (status) status.textContent = "";
  if ($("wf-upload-input")) $("wf-upload-input").value = "";
  if (okCount) toast(`已上传 ${okCount} 个工作流`, "ok");
  if (errors.length) toast(`工作流上传失败: ${errors.slice(0, 2).join("；")}`, "error");
  await loadWorkflows();
}

async function openWorkflowEditor(path) {
  editorWorkflowPath = path;
  $("wf-editor-title").textContent = path;
  $("wf-editor-text").value = "";
  $("wf-editor-text").readOnly = readonlyMode;
  $("wf-editor-save").disabled = readonlyMode;
  $("wf-editor-format").disabled = readonlyMode;
  $("wf-editor-status").textContent = "加载中...";
  $("wf-editor-modal").classList.remove("hidden");
  try {
    const res = await fetch(`/api/workflows/file?path=${encodeURIComponent(path)}`);
    const raw = await res.text();
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try { msg = JSON.parse(raw).error || msg; } catch {}
      throw new Error(msg);
    }
    if (editorWorkflowPath !== path) return;
    try {
      const parsed = JSON.parse(raw);
      $("wf-editor-text").value = JSON.stringify(parsed, null, 2);
      $("wf-editor-status").textContent = readonlyMode ? "只读预览模式" : "JSON 校验正常（支持直接编辑并保存）";
    } catch {
      $("wf-editor-text").value = raw;
      $("wf-editor-status").textContent = "注意：当前文件 JSON 解析异常，保存前请修正";
    }
  } catch (err) {
    $("wf-editor-status").textContent = `加载失败: ${err.message}`;
    toast(`读取工作流失败: ${err.message}`, "error");
  }
}

function closeWorkflowEditor() {
  $("wf-editor-modal").classList.add("hidden");
  editorWorkflowPath = null;
}

function formatWorkflowEditor() {
  const ta = $("wf-editor-text");
  try {
    const obj = JSON.parse(ta.value);
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
      throw new Error("顶层必须是 JSON 对象 ({...})");
    }
    ta.value = JSON.stringify(obj, null, 2);
    $("wf-editor-status").textContent = "已格式化 JSON";
  } catch (err) {
    $("wf-editor-status").textContent = `JSON 格式错误: ${err.message}`;
    toast(`JSON 格式错误: ${err.message}`, "error");
  }
}

async function saveWorkflowEditor() {
  if (readonlyMode || !editorWorkflowPath) return;
  const content = $("wf-editor-text").value;
  try {
    const obj = JSON.parse(content);
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
      throw new Error("顶层必须是 JSON 对象 ({...})");
    }
  } catch (err) {
    $("wf-editor-status").textContent = `JSON 校验失败: ${err.message}`;
    toast(`保存前校验失败: ${err.message}`, "error");
    return;
  }
  const btn = $("wf-editor-save");
  btn.disabled = true;
  btn.textContent = "保存中...";
  try {
    const res = await fetch("/api/workflows/save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: editorWorkflowPath, content }),
    });
    const d = await res.json();
    if (!res.ok || !d.ok) throw new Error(d.error || `HTTP ${res.status}`);
    toast(`已保存工作流 ${editorWorkflowPath}`, "ok");
    closeWorkflowEditor();
    await loadWorkflows();
  } catch (err) {
    $("wf-editor-status").textContent = `保存失败: ${err.message}`;
    toast(`保存工作流失败: ${err.message}`, "error");
  } finally {
    btn.disabled = readonlyMode;
    btn.textContent = "保存修改";
  }
}

function promptDeleteWorkflow(path) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用删除工作流", "error");
    return;
  }
  const wf = workflowItems.find((w) => w.path === path);
  const sizeTxt = wf ? `（${fmtBytes(wf.size_bytes)}）` : "";
  showConfirm({
    title: "确认删除工作流",
    desc: `确认将工作流 ${path}${sizeTxt} 移入回收站？文件保留 7 天，期间可在下方「回收站」中还原。`,
    listHtml: `<li>workflows/${esc(path)}</li>`,
    okLabel: "移入回收站",
    onOk: async () => {
      try {
        const res = await fetch("/api/workflows/delete", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ paths: [path] }),
        });
        const d = await res.json();
        if (!res.ok || !d.ok) throw new Error(d.error || `HTTP ${res.status}`);
        toast(`已将工作流 ${path} 移入回收站`, "ok");
        await Promise.all([loadWorkflows(), loadAssets()]);
      } catch (err) {
        toast(`删除工作流失败: ${err.message}`, "error");
      }
    },
  });
}

function assetKey(scope, path) {
  return `${scope}::${path}`;
}

function itemKey(it) {
  if (it.scope === "trash") return `trash::${it.trash_id}`;
  return assetKey(it.scope, it.path);
}

function fmtDateTime(ts) {
  if (!ts) return "--";
  const d = new Date(ts * 1000);
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const mi = String(d.getMinutes()).padStart(2, "0");
  return `${mm}-${dd} ${hh}:${mi}`;
}

function syncAssetSelectionUI() {
  const isTrash = assetScope === "trash";
  const visibleMap = new Map(assetItems.map((it) => [itemKey(it), it]));
  for (const key of Array.from(selectedAssetKeys)) {
    if (!visibleMap.has(key)) selectedAssetKeys.delete(key);
  }
  const selectedList = Array.from(selectedAssetKeys).map((k) => visibleMap.get(k)).filter(Boolean);
  const deletableCount = selectedList.filter((it) => !it.protected).length;

  $("ast-sel-count").textContent = selectedList.length;
  $("ast-del-count").textContent = deletableCount;
  $("ast-restore-count").textContent = selectedList.length;
  $("ast-purge-count").textContent = selectedList.length;
  $("ast-batch-zip").disabled = isTrash || selectedList.length === 0;
  $("ast-batch-del").disabled = isTrash || deletableCount === 0;
  $("ast-batch-zip").classList.toggle("hidden", isTrash);
  $("ast-batch-del").classList.toggle("hidden", isTrash);
  $("ast-trash-restore").classList.toggle("hidden", !isTrash);
  $("ast-trash-purge").classList.toggle("hidden", !isTrash);
  $("ast-empty-trash").classList.toggle("hidden", !isTrash);
  $("ast-trash-restore").disabled = selectedList.length === 0;
  $("ast-trash-purge").disabled = selectedList.length === 0;

  const allSelected = assetItems.length > 0 && assetItems.every((it) => selectedAssetKeys.has(itemKey(it)));
  $("ast-select-all").textContent = allSelected ? "取消全选" : "全选";
}

function renderAssetsGrid() {
  const grid = $("ast-grid");
  const isTrash = assetScope === "trash";
  if (!assetItems.length) {
    grid.innerHTML = `<div class="card asset-empty">当前筛选条件下暂无媒体资产</div>`;
    syncAssetSelectionUI();
    return;
  }

  grid.innerHTML = assetItems.map((it) => {
    const key = itemKey(it);
    const checked = selectedAssetKeys.has(key);
    const scopeLabel = isTrash ? "回收站" : (it.scope === "output" ? "已生成" : "已导入");
    const scopeBadgeClass = isTrash ? "trash" : it.scope;
    const typeBadge = it.media_type === "video" ? `<span class="mini-badge warn">视频</span>` : "";
    const folderBadge = it.folder ? `<span class="mini-badge neutral">${esc(it.folder)}</span>` : "";
    const lockBadge = it.protected ? `<span class="mini-badge warn" title="工作流默认占位图">默认占位</span>` : "";
    const dims = it.media_type === "workflow"
      ? `${it.node_count != null ? `${it.node_count} 节点` : "工作流"}`
      : it.media_type === "video"
      ? `${it.width && it.height ? `${it.width}×${it.height}` : "视频"}${it.duration_s != null ? ` · ${fmtDuration(it.duration_s)}` : ""}`
      : (it.width && it.height ? `${it.width}×${it.height}` : "--");
    const mediaTag = it.media_type === "workflow"
      ? `<div class="wf-json-placeholder"><div class="vp-icon">{ }</div><div class="vp-badge">工作流 JSON</div><div>点击查看或还原</div></div>`
      : it.media_type === "video"
      ? `<div class="video-placeholder">${PLAY_ICON_SVG}<div class="vp-badge">${esc(it.width && it.height ? `${it.width}×${it.height}` : "视频")}${it.duration_s != null ? ` · ${esc(fmtDuration(it.duration_s))}` : ""}</div><div>点击预览播放</div></div>`
      : `<img src="${esc(it.preview_url)}" alt="${esc(it.name)}" loading="lazy" />`;
    let actionsHtml;
    if (isTrash) {
      actionsHtml = `
        <button class="btn-ghost flex1" data-ast-restore="${esc(key)}" ${readonlyMode ? "disabled" : ""}>还原</button>
        <button class="btn-danger-outline flex1" data-ast-purge="${esc(key)}" ${readonlyMode ? "disabled" : ""}>彻底清除</button>`;
    } else {
      const delBtn = it.protected
        ? `<button class="btn-danger-outline flex1" disabled title="工作流默认占位图，已保护不可删除">已保护</button>`
        : `<button class="btn-danger-outline flex1" data-ast-del="${esc(key)}" title="移入回收站（保留 7 天）" ${readonlyMode ? "disabled" : ""}>删除</button>`;
      const toInputBtn = (it.scope === "output" && it.media_type === "image" && !it.protected && !readonlyMode)
        ? `<button class="btn-ghost flex1" data-ast-to-input="${esc(key)}" title="复制到 input/ 供图生视频/改图工作流使用">转为 Input</button>`
        : "";
      actionsHtml = `<a class="btn-ghost flex1" href="${esc(it.download_url)}" download="${esc(it.name)}">下载</a>${toInputBtn}${delBtn}`;
    }
    const timeLine = isTrash ? `删除于 ${fmtDateTime(it.deleted_at)}` : fmtDateTime(it.mtime);

    return `
      <div class="asset-card ${checked ? "selected" : ""}" data-ast-card="${esc(key)}">
        <div class="asset-thumb-box" data-ast-preview="${esc(key)}">
          <input type="checkbox" class="asset-chk" data-ast-chk="${esc(key)}" ${checked ? "checked" : ""} aria-label="选择 ${esc(it.path)}" />
          <div class="asset-badges">
            ${lockBadge}
            ${typeBadge}
            ${folderBadge}
            <span class="mini-badge ${scopeBadgeClass}">${scopeLabel}</span>
          </div>
          ${mediaTag}
        </div>
        <div class="asset-body">
          <div class="asset-name mono" title="${esc((it.orig_scope || it.scope) + "/" + it.path)}">${esc(it.path)}</div>
          <div class="asset-meta">
            <span>${dims} · ${esc(it.ext)}</span>
            <span>${esc(fmtBytes(it.size_bytes))}</span>
          </div>
          <div class="muted">${timeLine}</div>
          <div class="asset-card-actions">
            ${actionsHtml}
          </div>
        </div>
      </div>
    `;
  }).join("");

  syncAssetSelectionUI();
}

async function loadAssets() {
  const seq = ++assetReqSeq;
  const q = $("ast-search").value.trim();
  if (assetScope === "trash") {
    try {
      const res = await fetch("/api/assets/trash");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (seq !== assetReqSeq) return;
      let items = (data.items || []).map((it) => ({
        ...it,
        orig_scope: it.scope,
        scope: "trash",
        mtime: it.deleted_at,
      }));
      if (q) {
        const ql = q.toLowerCase();
        items = items.filter((it) => (it.name || "").toLowerCase().includes(ql) || (it.path || "").toLowerCase().includes(ql));
      }
      assetItems = items;
      $("ast-cnt-trash").textContent = data.count ?? items.length;
      $("ast-summary").textContent = `回收站 ${data.count ?? 0} 项 · ${fmtBytes(data.total_bytes || 0)}（删除后保留 7 天，可还原）`;
      renderAssetsGrid();
    } catch (err) {
      toast(`回收站加载失败: ${err.message}`, "error");
    }
    return;
  }
  try {
    const res = await fetch(`/api/assets?scope=${encodeURIComponent(assetScope)}&q=${encodeURIComponent(q)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    if (seq !== assetReqSeq) return;
    assetItems = data.items || [];
    const cnt = data.counts || {};
    const sz = data.sizes || {};
    $("ast-cnt-all").textContent = cnt.total ?? 0;
    $("ast-cnt-out").textContent = cnt.output ?? 0;
    $("ast-cnt-in").textContent = cnt.input ?? 0;
    $("ast-cnt-trash").textContent = cnt.trash ?? 0;
    $("ast-summary").textContent = `共 ${cnt.total ?? 0} 项 · 总计 ${fmtBytes(sz.total_bytes || 0)}（生成 ${fmtBytes(sz.output_bytes || 0)} / 导入 ${fmtBytes(sz.input_bytes || 0)}）`;
    renderAssetsGrid();
  } catch (err) {
    toast(`媒体资产加载失败: ${err.message}`, "error");
  }
}

function openAssetPreview(key) {
  const it = assetItems.find((x) => itemKey(x) === key);
  if (!it) return;
  showAssetInModal(it);
}

function showAssetInModal(it) {
  if (!it) return;
  activeModalAsset = it;
  const badge = $("modal-scope-badge");
  if (it.scope === "trash") {
    badge.textContent = "回收站";
    badge.className = "mini-badge trash";
  } else {
    badge.textContent = it.scope === "output" ? "已生成 Output" : "已导入 Input";
    badge.className = `mini-badge ${it.scope}`;
  }
  $("modal-title").textContent = it.path;
  const wrapEl = $("modal-img-wrap");
  const existingImg = $("modal-img");
  if (existingImg) existingImg.remove();
  const vidEl = $("modal-video");
  if (it.media_type === "workflow") {
    vidEl.pause();
    vidEl.style.display = "none";
    vidEl.removeAttribute("src");
  } else if (it.media_type === "video") {
    vidEl.style.display = "block";
    vidEl.src = it.preview_url;
  } else {
    vidEl.pause();
    vidEl.style.display = "none";
    vidEl.removeAttribute("src");
    const imgEl = document.createElement("img");
    imgEl.id = "modal-img";
    imgEl.alt = it.name || "媒体预览";
    imgEl.src = it.preview_url;
    wrapEl.prepend(imgEl);
  }
  const videoDims = it.width && it.height ? `${it.width}×${it.height}` : "有声视频";
  const dims = it.media_type === "workflow"
    ? "工作流 JSON"
    : it.media_type === "video"
    ? `${videoDims}${it.duration_s != null ? ` · ${fmtDuration(it.duration_s)}` : ""}`
    : (it.width && it.height ? `${it.width}×${it.height}` : "--");
  $("modal-meta").textContent = `${dims} · ${it.ext} · ${fmtBytes(it.size_bytes)} · ${fmtDateTime(it.mtime)}`;
  $("modal-download").href = it.download_url || it.preview_url || "#";
  $("modal-download").setAttribute("download", it.name);
  const delBtn = $("modal-delete");
  const restoreBtn = $("modal-restore");
  if (it.scope === "trash") {
    delBtn.style.display = "none";
    restoreBtn.style.display = readonlyMode ? "none" : "";
    restoreBtn.disabled = readonlyMode;
  } else {
    restoreBtn.style.display = "none";
    delBtn.style.display = "";
    delBtn.disabled = Boolean(it.protected);
    delBtn.textContent = it.protected ? "默认占位不可删" : "移入回收站";
  }
  const toInputBtn = $("modal-to-input");
  toInputBtn.style.display = (it.scope === "output" && it.media_type === "image" && !it.protected) ? "" : "none";
  loadAssetMetadata(it);
  $("asset-modal").classList.remove("hidden");
}

async function loadAssetMetadata(it) {
  const panel = $("modal-meta-content");
  const copyBtn = $("btn-copy-prompt");
  modalMetaData = null;
  copyBtn.disabled = true;
  if (it.scope === "trash") {
    panel.textContent = "回收站项目：还原后可查看生成元数据。";
    return;
  }
  panel.textContent = "解析中...";
  try {
    const r = await fetch(`/api/assets/metadata?scope=${encodeURIComponent(it.scope)}&path=${encodeURIComponent(it.path)}`);
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
    if (!activeModalAsset || itemKey(activeModalAsset) !== itemKey(it)) return;
    modalMetaData = d;
    renderMetadataPanel(d);
    copyBtn.disabled = !(d.summary && (d.summary.positive || d.summary.negative));
  } catch (err) {
    panel.textContent = `元数据解析失败: ${err.message}`;
  }
}

function renderMetadataPanel(d) {
  const panel = $("modal-meta-content");
  if (d.media_type === "video") {
    const parts = [];
    if (d.width && d.height) parts.push(`分辨率 ${d.width}×${d.height}`);
    if (d.duration_s != null) parts.push(`时长 ${fmtDuration(d.duration_s)}`);
    panel.innerHTML = `<div>${esc(parts.join(" · ") || "视频文件")}</div><div class="muted" style="margin-top:6px;">该视频未内嵌 Prompt 元数据（仅解析 MP4 时长/分辨率）。</div>`;
    return;
  }
  if (!d.summary) {
    panel.textContent = "该图片未检测到 ComfyUI PNG 内嵌元数据（prompt/workflow）。";
    return;
  }
  const s = d.summary;
  const rows = [];
  if (s.positive) rows.push(`<div class="meta-section-title">正向 Prompt</div><div>${esc(s.positive)}</div>`);
  if (s.negative) rows.push(`<div class="meta-section-title">负向 Prompt</div><div>${esc(s.negative)}</div>`);
  const kv = [];
  if (s.models && s.models.length) kv.push(["模型", s.models.join(", ")]);
  if (s.seed != null) kv.push(["Seed", s.seed]);
  if (s.steps != null) kv.push(["Steps", s.steps]);
  if (s.cfg != null) kv.push(["CFG", s.cfg]);
  if (s.sampler) kv.push(["Sampler", s.sampler]);
  if (s.scheduler) kv.push(["Scheduler", s.scheduler]);
  if (d.width && d.height) kv.push(["尺寸", `${d.width}×${d.height}`]);
  if (kv.length) {
    rows.push(`<div class="meta-section-title">关键参数</div>` + kv.map(([k, v]) => `<div><span class="muted">${esc(k)}:</span> ${esc(String(v))}</div>`).join(""));
  }
  panel.innerHTML = rows.join("") || "未提取到结构化参数";
}

function closeAssetPreview() {
  $("asset-modal").classList.add("hidden");
  const imgEl = $("modal-img");
  if (imgEl) imgEl.remove();
  const vidEl = $("modal-video");
  if (vidEl) {
    vidEl.pause();
    vidEl.removeAttribute("src");
  }
  activeModalAsset = null;
  modalMetaData = null;
  $("btn-copy-prompt").disabled = true;
}

function showConfirm({ title, desc, listHtml = "", okLabel = "确认", danger = true, onOk }) {
  $("confirm-title").textContent = title;
  $("confirm-desc").textContent = desc;
  $("confirm-list").innerHTML = listHtml;
  const okBtn = $("confirm-ok");
  okBtn.textContent = okLabel;
  okBtn.className = danger ? "btn-danger-solid" : "btn-primary";
  pendingConfirmAction = onOk;
  $("confirm-modal").classList.remove("hidden");
}

function closeConfirmModal() {
  $("confirm-modal").classList.add("hidden");
  pendingConfirmAction = null;
}

async function runConfirmAction() {
  const fn = pendingConfirmAction;
  if (!fn) return;
  const btn = $("confirm-ok");
  btn.disabled = true;
  const originalLabel = btn.textContent;
  btn.textContent = "执行中...";
  try {
    await fn();
  } finally {
    btn.disabled = false;
    btn.textContent = originalLabel;
    closeConfirmModal();
  }
}

function promptDeleteAssets(items) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用删除操作", "error");
    return;
  }
  const valid = items.filter((it) => !it.protected);
  if (!valid.length) {
    toast("所选资产受保护，无法删除", "error");
    return;
  }
  const totalBytes = valid.reduce((acc, it) => acc + (it.size_bytes || 0), 0);
  const skipped = items.length - valid.length;
  const skipHint = skipped > 0 ? `（已自动跳过 ${skipped} 项默认占位文件）` : "";
  const previewNames = valid.slice(0, 6).map((it) => `<li>${esc(it.scope)}/${esc(it.path)}</li>`).join("");
  const more = valid.length > 6 ? `<li>... 还有 ${valid.length - 6} 项</li>` : "";
  showConfirm({
    title: "确认移入回收站",
    desc: `确认将以下 ${valid.length} 项媒体文件（共 ${fmtBytes(totalBytes)}）移入回收站？文件保留 7 天，期间可随时还原。${skipHint}`,
    listHtml: previewNames + more,
    okLabel: "确认移入回收站",
    onOk: () => executeDelete(valid),
  });
}

async function executeDelete(valid) {
  const refs = valid.map((it) => ({ scope: it.scope, path: it.path }));
  try {
    const res = await fetch("/api/assets/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items: refs }),
    });
    const body = await res.json();
    if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
    for (const d of (body.deleted || [])) {
      selectedAssetKeys.delete(assetKey(d.scope, d.path));
    }
    if (activeModalAsset && (body.deleted || []).some((d) => d.scope === activeModalAsset.scope && d.path === activeModalAsset.path)) {
      closeAssetPreview();
    }
    toast(`已将 ${(body.deleted || []).length} 项媒体移入回收站（${fmtBytes(body.trashed_bytes || 0)}），7 天内可还原`, "ok");
    await loadAssets();
  } catch (err) {
    toast(`删除失败: ${err.message}`, "error");
  }
}

async function toInputAssets(items) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用素材复制", "error");
    return;
  }
  const refs = items.filter((it) => it.scope === "output" && it.media_type === "image").map((it) => ({ scope: it.scope, path: it.path }));
  if (!refs.length) {
    toast("仅支持 Output 中的图片转为 Input", "info");
    return;
  }
  try {
    const res = await fetch("/api/assets/to-input", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items: refs }),
    });
    const body = await res.json();
    if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
    const copied = body.copied || [];
    toast(`已复制 ${copied.length} 项到 input/：${copied[0]?.path || ""}${copied.length > 1 ? " 等" : ""}`, "ok");
    closeAssetPreview();
    await loadAssets();
  } catch (err) {
    toast(`转为 Input 失败: ${err.message}`, "error");
  }
}

async function uploadAssetFiles(fileList) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用素材上传", "error");
    return;
  }
  const files = Array.from(fileList || []);
  if (!files.length) return;
  const subdir = $("ast-upload-subdir").value.trim();
  const status = $("ast-upload-status");
  let okCount = 0;
  const errors = [];
  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    status.textContent = `上传中 ${i + 1}/${files.length}: ${f.name}`;
    if (f.size > 50 * 1024 * 1024) {
      errors.push(`${f.name}: 超过 50 MiB`);
      continue;
    }
    const fd = new FormData();
    fd.append("file", f, f.name);
    if (subdir) fd.append("subdir", subdir);
    try {
      const res = await fetch("/api/assets/upload", { method: "POST", body: fd });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
      okCount++;
    } catch (err) {
      errors.push(`${f.name}: ${err.message}`);
    }
  }
  status.textContent = "";
  if (okCount) toast(`已上传 ${okCount} 个素材到 input/`, "ok");
  if (errors.length) toast(`部分上传失败: ${errors.slice(0, 2).join("；")}`, "error");
  $("ast-upload-input").value = "";
  await loadAssets();
}

async function restoreTrashItems(items) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用回收站还原", "error");
    return;
  }
  const ids = items.map((it) => it.trash_id).filter(Boolean);
  if (!ids.length) return;
  try {
    const res = await fetch("/api/assets/trash/restore", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ trash_ids: ids }),
    });
    const body = await res.json();
    if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
    const restored = body.restored || [];
    const renamed = restored.filter((r) => r.renamed).length;
    toast(`已还原 ${restored.length} 项${renamed ? `（其中 ${renamed} 项因重名已自动改名）` : ""}`, "ok");
    restored.forEach((r) => selectedAssetKeys.delete(`trash::${r.trash_id}`));
    await loadAssets();
  } catch (err) {
    toast(`还原失败: ${err.message}`, "error");
  }
}

function promptPurgeTrash(items, purgeAll = false) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用永久清除", "error");
    return;
  }
  const totalBytes = items.reduce((acc, it) => acc + (it.size_bytes || 0), 0);
  const previewNames = items.slice(0, 6).map((it) => `<li>${esc(it.orig_scope || it.scope)}/${esc(it.path)}</li>`).join("");
  const more = items.length > 6 ? `<li>... 还有 ${items.length - 6} 项</li>` : "";
  showConfirm({
    title: purgeAll ? "确认清空回收站" : "确认彻底清除",
    desc: purgeAll
      ? `将永久删除回收站中的全部 ${items.length} 项文件（共 ${fmtBytes(totalBytes)}），不可恢复。`
      : `将永久删除以下 ${items.length} 项文件（共 ${fmtBytes(totalBytes)}），不可恢复。`,
    listHtml: previewNames + more,
    okLabel: purgeAll ? "清空回收站" : "彻底清除",
    onOk: async () => {
      try {
        const res = await fetch("/api/assets/trash/purge", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(purgeAll ? { all: true } : { trash_ids: items.map((it) => it.trash_id) }),
        });
        const body = await res.json();
        if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
        toast(`已永久清除 ${(body.purged || []).length} 项，释放 ${fmtBytes(body.freed_bytes || 0)}`, "ok");
        selectedAssetKeys.clear();
        await loadAssets();
      } catch (err) {
        toast(`彻底清除失败: ${err.message}`, "error");
      }
    },
  });
}

async function downloadSelectedZip() {
  const visibleMap = new Map(assetItems.map((it) => [assetKey(it.scope, it.path), it]));
  const items = Array.from(selectedAssetKeys).map((k) => visibleMap.get(k)).filter(Boolean);
  if (!items.length) return;
  if (items.length === 1) {
    const a = document.createElement("a");
    a.href = items[0].download_url;
    a.download = items[0].name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    return;
  }
  const btn = $("ast-batch-zip");
  btn.disabled = true;
  try {
    const res = await fetch("/api/assets/zip", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items: items.map((it) => ({ scope: it.scope, path: it.path })) }),
    });
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try { msg = (await res.json()).error || msg; } catch {}
      throw new Error(msg);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `comfyui-assets-${items.length}.zip`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    toast(`已打包下载 ${items.length} 项媒体`, "ok");
  } catch (err) {
    toast(`打包下载失败: ${err.message}`, "error");
  } finally {
    syncAssetSelectionUI();
  }
}

// ---------------------------------------------------------------------------
// Preset-driven mode cards, playground, notifications, automation
// ---------------------------------------------------------------------------
async function loadPresets(force = false) {
  if (presetData && !force) { renderModeCards(); return; }
  try {
    const r = await fetch("/api/presets");
    if (!r.ok) return;
    presetData = await r.json();
  } catch {
    return;
  }
  renderModeCards();
}

function presetTarget(p) {
  if (p.target) return p.target;
  const low = String(p.service_unit || "").toLowerCase();
  if (low.includes("nemochonk")) return "nemochonk";
  if (low.includes("glimmer") || low.includes("muse")) return "glimmer";
  return low.includes("comfy") ? "comfyui" : "qwen4";
}

function renderModeCards() {
  const container = $("mode-cards");
  if (!container || !presetData) return;
  const presetsList = presetData.presets || [];
  const mode = latestOverview?.active_mode;
  const busy = Boolean(latestOverview?.transition?.switching) || readonlyMode;
  let activePreset = null;
  if (presetData.active_mode === mode && presetData.active_preset_id) activePreset = presetData.active_preset_id;
  if (!activePreset) {
    const candidates = presetsList.filter((p) => presetTarget(p) === mode);
    if (candidates.length) activePreset = candidates[0].id;
  }
  const { strataBase, comfyUrl } = serviceUrls();
  const sig = JSON.stringify({
    ids: presetsList.map((p) => p.id),
    activePreset,
    busy,
    loaded: Boolean(latestOverview?.strata?.loaded),
    strataBase,
    comfyUrl,
  });
  if (container.dataset.sig === sig && container.innerHTML.trim()) return;
  container.dataset.sig = sig;
  container.innerHTML = presetsList.map((p) => {
    const target = presetTarget(p);
    const active = p.id === activePreset;
    const loaded = isLlmMode(target) ? Boolean(latestOverview?.strata?.loaded) : true;
    const stateCls = active ? (loaded ? "running" : "loading") : "";
    const stateText = active ? (loaded ? "运行中" : "加载中") : "待机";
    const vramTxt = p.vram_est_mib ? `预估 ${(p.vram_est_mib / 1024).toFixed(1)} GiB` : "";
    const metaParts = [p.port ? `:${p.port}` : "", vramTxt].filter(Boolean).join(" · ");
    const openUrl = target === "comfyui" ? comfyUrl : `${strataBase}/`;
    const actionsHtml = active
      ? `<a class="btn-primary btn-sm" href="${esc(openUrl)}" target="_blank" rel="noopener">打开界面</a><button type="button" class="btn-ghost btn-sm" data-restart="${esc(target)}" ${busy ? "disabled" : ""}>重启</button>`
      : `<button type="button" class="btn-ghost btn-sm" data-switch-preset="${esc(p.id)}" ${busy ? "disabled" : ""}>切换</button>`;
    return `
      <div class="mode-row mode-card ${active ? "active" : ""} ${busy ? "disabled" : ""}" data-preset="${esc(p.id)}" data-target="${esc(target)}">
        <div class="mode-row-left">
          <div class="mode-icon-box">${presetIconSvg(target)}</div>
          <div class="mode-info">
            <div class="mode-name">${esc(p.title)}</div>
            ${p.desc ? `<div class="mode-desc">${esc(p.desc)}</div>` : ""}
            ${metaParts ? `<div class="mode-meta mono">${esc(metaParts)}</div>` : ""}
          </div>
        </div>
        <div class="mode-row-right">
          <span class="mode-state ${stateCls}"><span class="state-dot"></span>${stateText}</span>
          ${actionsHtml}
        </div>
      </div>`;
  }).join("") || `<div class="muted">未配置任何预设（presets.json）</div>`;
}

function presetLabel(p) {
  return p?.title || p?.id || "预设";
}

function doSwitchPreset(presetId) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用预设切换", "error");
    return;
  }
  const p = (presetData?.presets || []).find((x) => x.id === presetId);
  if (!p) return;
  const target = presetTarget(p);
  if (presetData?.active_mode === latestOverview?.active_mode && presetData?.active_preset_id === presetId) {
    toast(`已是预设「${presetLabel(p)}」`, "info");
    return;
  }
  const busyParts = describeBusyTasks();
  const sameTarget = latestOverview?.active_mode === target;
  const needConfirm = busyParts.length > 0 || sameTarget;
  if (!needConfirm) {
    doSwitchPresetForce(presetId);
    return;
  }
  let desc = sameTarget
    ? `当前已运行 ${target}，切换至预设「${presetLabel(p)}」可能需要重启服务以应用参数。`
    : `将切换至预设「${presetLabel(p)}」（${target}${p.strata_config_overrides ? "，将先应用 Strata 配置预设" : ""}）。`;
  if (busyParts.length > 0) {
    desc += `\n注意：当前有推理/生图任务正在运行（${busyParts.join("；")}），切换将立即中断这些任务。`;
  }
  showConfirm({
    title: "确认切换预设",
    desc,
    okLabel: "确认执行",
    onOk: () => doSwitchPresetForce(presetId),
  });
}

async function doSwitchPresetForce(presetId) {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用预设切换", "error");
    return;
  }
  const p = (presetData?.presets || []).find((x) => x.id === presetId);
  $("transition-banner").classList.remove("hidden");
  $("transition-text").textContent = `正在切换到预设「${presetLabel(p)}」...`;
  document.querySelectorAll("#mode-cards .mode-card").forEach((c) => c.classList.add("disabled"));
  $("btn-stop-all").disabled = true;
  try {
    const res = await fetch("/api/mode", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preset_id: presetId }),
    });
    const body = await res.json();
    if (!res.ok || !body.ok) throw new Error(body.error || `HTTP ${res.status}`);
    if (body.overview) renderOverview(body.overview);
    toast(body.detail || "切换完成", "ok");
    setTimeout(() => { loadPresets(true); fetchOverviewOnce(); }, 1500);
  } catch (err) {
    toast(`切换失败: ${err.message}`, "error");
    fetchOverviewOnce();
  }
}

// ---- Playground ------------------------------------------------------------
function renderSnippet() {
  const codeEl = $("snippet-code");
  if (!codeEl) return;
  const modelId = (latestOverview?.strata?.model_id) || "local-llm";
  const { strataBase } = serviceUrls();
  const sig = `${snippetKind}::${strataBase}::${modelId}`;
  if (codeEl.dataset.sig === sig) return;
  codeEl.dataset.sig = sig;
  const base = strataBase;
  const apiKeyText = "not-needed";
  let code = "";
  if (snippetKind === "python") {
    code = [
      "from openai import OpenAI",
      "",
      `client = OpenAI(base_url="${base}/v1", api_key="${apiKeyText}")`,
      "resp = client.chat.completions.create(",
      `    model="${modelId}",`,
      '    messages=[{"role": "user", "content": "你好，请介绍一下自己"}],',
      ")",
      "print(resp.choices[0].message.content)",
    ].join("\n");
  } else if (snippetKind === "claude") {
    code = [
      `export ANTHROPIC_BASE_URL="${base}"`,
      `export ANTHROPIC_AUTH_TOKEN="${apiKeyText}"`,
      'export ANTHROPIC_MODEL="claude-sonnet-4-5"   # Strata 忽略 Claude 模型名',
      "claude",
    ].join("\n");
  } else {
    code = [
      `curl ${base}/v1/chat/completions \\`,
      "  -H 'Content-Type: application/json' \\",
      `  -d '{"model":"${modelId}","messages":[{"role":"user","content":"你好，请介绍一下自己"}]}'`,
    ].join("\n");
  }
  codeEl.textContent = code;
}

async function runPlayground() {
  const prompt = $("pg-prompt").value.trim();
  if (!prompt) {
    toast("请输入测试 Prompt", "info");
    return;
  }
  const btn = $("btn-pg-run");
  btn.disabled = true;
  btn.textContent = "测试中...";
  const resultEl = $("pg-result");
  resultEl.classList.remove("hidden");
  $("pg-metrics").textContent = "正在请求 Strata 并流式统计 TTFT / tok/s...";
  $("pg-output").textContent = "";
  try {
    const maxTokens = Math.max(1, Math.min(4096, Number($("pg-max-tokens").value) || 256));
    const res = await fetch("/api/playground/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        prompt,
        max_tokens: maxTokens,
        image_data_url: pgImageDataUrl || null,
      }),
    });
    const d = await res.json();
    if (!res.ok || !d.ok) throw new Error(d.error || `HTTP ${res.status}`);
    $("pg-metrics").innerHTML = `
      <span class="mini-badge green">TTFT ${d.ttft_s != null ? d.ttft_s + "s" : "--"}</span>
      <span class="mini-badge blue">${d.tok_s != null ? d.tok_s : "--"} tok/s</span>
      <span class="mini-badge neutral">${d.tokens ?? "--"} tokens</span>
      <span class="mini-badge neutral">总耗时 ${d.elapsed_s ?? "--"}s</span>
      <span class="mini-badge neutral">模型 ${esc(d.model || "--")}</span>`;
    const parts = [];
    if (d.reasoning) parts.push(`【思考过程】\n${d.reasoning}`);
    parts.push(d.text || "(空响应)");
    $("pg-output").textContent = parts.join("\n\n");
  } catch (err) {
    $("pg-metrics").textContent = `测试失败: ${err.message}`;
  } finally {
    btn.disabled = false;
    btn.textContent = "发送测试";
  }
}

// ---- Desktop notifications + idle automation -------------------------------
function notifySupported() {
  return typeof Notification !== "undefined";
}

function sendDesktopNotification(title, body) {
  if (!notifyEnabled || !notifySupported() || Notification.permission !== "granted") return;
  try {
    new Notification(title, { body });
  } catch {
    // ignore
  }
}

function handleNotifications(data, trans, mode) {
  const wasSwitching = Boolean(window.__wasSwitching);
  const lastFinished = window.__lastFinishedAt || 0;
  if (wasSwitching && !trans.switching && trans.last_finished_at && trans.last_finished_at !== lastFinished) {
    window.__lastFinishedAt = trans.last_finished_at;
    if (trans.last_error) {
      sendDesktopNotification("ai-console 操作失败", trans.last_error);
    } else {
      sendDesktopNotification("ai-console 操作完成", `目标 ${trans.last_target || ""} 已处理完成`);
    }
  }
  window.__wasSwitching = Boolean(trans.switching);

  const comfy = data.comfyui || {};
  const qTotal = Number(comfy.queue_running || 0) + Number(comfy.queue_pending || 0);
  const prevQ = window.__prevComfyQ;
  if (prevQ != null && prevQ > 0 && qTotal === 0) {
    sendDesktopNotification("ComfyUI 任务队列已清空", "长任务可能已完成或已中断，请查看生成结果");
  }
  window.__prevComfyQ = qTotal;
}

async function loadIdleAutomation() {
  try {
    const r = await fetch("/api/automation/idle");
    if (!r.ok) return;
    const d = await r.json();
    $("idle-auto-enabled").checked = Boolean(d.enabled);
    $("idle-auto-minutes").value = d.minutes ?? 30;
    $("idle-status").textContent = `当前空闲 ${fmtUptime(d.idle_s || 0)} · 模式 ${d.active_mode || "--"} · ${d.enabled ? "策略已启用" : "策略已关闭"}`;
  } catch {
    // ignore
  }
}

async function saveIdleAutomation() {
  if (readonlyMode) {
    toast("当前为只读模式，已禁用策略修改", "error");
    return;
  }
  try {
    const enabled = $("idle-auto-enabled").checked;
    const minutes = Math.max(1, Math.min(1440, Number($("idle-auto-minutes").value) || 30));
    const r = await fetch("/api/automation/idle", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled, minutes }),
    });
    const d = await r.json();
    if (!r.ok || !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
    toast(enabled ? `已启用空闲自动停机（空闲 ${minutes} 分钟）` : "已关闭空闲自动停机", "ok");
    loadIdleAutomation();
  } catch (err) {
    toast(`保存自动停机策略失败: ${err.message}`, "error");
  }
}

// ---- Log center helpers ----------------------------------------------------
function highlightLogText(text) {
  const cls = { ERROR: "log-hl-error", FATAL: "log-hl-error", ERR: "log-hl-error", WARN: "log-hl-warn", WARNING: "log-hl-warn", OOM: "log-hl-oom" };
  return String(text || "").split("\n").map((line) =>
    esc(line).replace(/\b(ERROR|FATAL|ERR|WARNING|WARN|OOM)\b/g, (m) => `<span class="${cls[m]}">${m}</span>`)
  ).join("\n");
}

async function exportLogsTxt() {
  const unit = $("log-unit").value;
  const lines = $("log-lines").value;
  const q = $("log-search").value.trim();
  try {
    const r = await fetch(`/api/logs?unit=${encodeURIComponent(unit)}&lines=${encodeURIComponent(lines)}&q=${encodeURIComponent(q)}`);
    const d = await r.json();
    const text = (d.lines || []).join("\n");
    const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `ai-console-${unit}-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.txt`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    toast(`已导出 ${unit} 日志 ${(d.lines || []).length} 行`, "ok");
  } catch (err) {
    toast(`导出日志失败: ${err.message}`, "error");
  }
}

function closeMobileSidebar() {
  const layout = $("app-layout");
  const backdrop = $("sidebar-backdrop");
  if (layout) layout.classList.remove("sidebar-mobile-open");
  if (backdrop) backdrop.classList.add("hidden");
}

function switchTab(tab) {
  currentTab = tab;
  document.querySelectorAll(".nav-item").forEach((b) => {
    const active = b.dataset.tab === tab;
    b.classList.toggle("active", active);
    if (active) {
      if ($("bc-group")) $("bc-group").textContent = b.dataset.group || "控制台";
      if ($("bc-page")) $("bc-page").textContent = b.dataset.label || "";
    }
  });
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
  closeMobileSidebar();
  if (tab === "overview") {
    if (latestOverview) renderOverview(latestOverview);
    loadOverviewRecentOutputs(true);
  } else if (tab === "logs") {
    loadLogs();
    if (!logTimer && $("log-auto").checked) {
      logTimer = setInterval(() => { if (currentTab === "logs" && $("log-auto").checked) loadLogs(); }, 3000);
    }
  } else if (tab === "strata") {
    if (latestOverview) renderOverview(latestOverview);
    else renderSnippet();
    if (latestOverview?.strata?.reachable && !strataConfig) loadStrataConfig();
  } else if (tab === "assets") {
    loadWorkflows();
    loadAssets();
  } else if (tab === "inventory") {
    loadInventory();
  } else if (tab === "monitor") {
    if (latestOverview) updateMonitorKpis(latestOverview);
    // Immediately repaint charts & load workload history when entering the monitor tab.
    if (chartRange !== "3m") {
      loadRangeHistory(chartRange);
    } else {
      loadMonitorWorkloads("3m");
      renderMonitor();
    }
  }
}

function connectSSE() {
  const dot = $("sse-dot");
  const es = new EventSource("/api/events");
  es.onopen = () => dot.classList.add("live");
  es.onmessage = (ev) => {
    dot.classList.add("live");
    try {
      const payload = JSON.parse(ev.data);
      if (payload.type === "init") {
        const ov = payload.overview || {};
        if (Array.isArray(ov.history)) {
          ovHistory = ov.history.slice(-90);
        }
        if (chartRange === "3m") {
          chartHistory = Array.isArray(ov.history) ? ov.history : [];
        }
        renderOverview(ov);
      } else if (payload.type === "tick") {
        const ov = payload.overview || {};
        const sample = payload.sample || ov.sample;
        if (sample) {
          ovHistory.push(sample);
          if (ovHistory.length > 90) ovHistory = ovHistory.slice(-90);
        }
        if (sample && chartRange === "3m") {
          chartHistory.push(sample);
          if (chartHistory.length > 90) chartHistory = chartHistory.slice(-90);
          maybeRefreshRangeHistory();
        }
        renderOverview(ov);
        if (sample && chartRange !== "3m") {
          chartRangeStale = true;
          maybeRefreshRangeHistory();
        }
      } else if (Array.isArray(payload.history)) {
        // legacy full snapshot support
        ovHistory = payload.history.slice(-90);
        chartHistory = payload.history;
        renderOverview(payload);
      } else {
        renderOverview(payload);
      }
    } catch {
      // ignore parse issue
    }
  };
  es.onerror = () => {
    dot.classList.remove("live");
  };
}

function applyReadonlyUI() {
  const badge = $("readonly-badge");
  if (badge) badge.classList.toggle("hidden", !readonlyMode);
  if (!readonlyMode) return;
  const ids = [
    "btn-stop-all", "btn-strata-save", "btn-strata-save-restart", "btn-strata-recommend",
    "btn-strata-unload", "btn-strata-load", "btn-comfy-interrupt", "btn-comfy-clear",
    "btn-idle-save", "idle-auto-enabled", "idle-auto-minutes", "ast-upload-input",
    "ast-upload-subdir", "ast-batch-del", "ast-trash-restore", "ast-trash-purge",
    "ast-empty-trash", "wf-upload-input", "wf-upload-subdir", "wf-editor-save",
  ];
  ids.forEach((id) => {
    const el = $(id);
    if (!el) return;
    if (el.type === "checkbox" || el.type === "number" || el.type === "file" || el.tagName === "INPUT") el.disabled = true;
    else el.disabled = true;
  });
  renderModeCards();
  if (assetItems.length) renderAssetsGrid();
  if (workflowItems.length) renderWorkflowsList();
}

function updateAuthSettingsButton() {
  const label = $("auth-settings-label");
  if (label) label.textContent = `口令：${authRequired ? "开启" : "关闭"}`;
  const button = $("btn-auth-settings");
  if (button) button.classList.toggle("enabled", authRequired);
}

function closeAuthSettings() {
  const modal = $("auth-settings-modal");
  if (modal) modal.classList.add("hidden");
  const error = $("auth-settings-error");
  if (error) error.textContent = "";
}

async function openAuthSettings() {
  const modal = $("auth-settings-modal");
  if (!modal) return;
  try {
    const r = await fetch("/api/auth/settings");
    if (r.status === 401) {
      $("auth-modal").classList.remove("hidden");
      return;
    }
    const d = await r.json();
    if (!r.ok || !d.ok) throw new Error(d.error || "无法读取口令设置");
    $("auth-enabled-input").checked = Boolean(d.enabled);
    $("auth-settings-token-input").value = "";
    $("auth-settings-error").textContent = "";
    modal.classList.remove("hidden");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function saveAuthSettings() {
  const button = $("btn-auth-settings-save");
  const error = $("auth-settings-error");
  const enabled = $("auth-enabled-input").checked;
  const token = $("auth-settings-token-input").value;
  button.disabled = true;
  button.textContent = "保存中...";
  error.textContent = "";
  try {
    const r = await fetch("/api/auth/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled, token: token || null }),
    });
    const d = await r.json();
    if (!r.ok || !d.ok) throw new Error(d.error || "保存失败");
    authRequired = Boolean(d.enabled);
    updateAuthSettingsButton();
    closeAuthSettings();
    toast(enabled ? "已启用登录口令" : "已关闭登录口令", "ok");
    window.setTimeout(() => window.location.reload(), 250);
  } catch (err) {
    error.textContent = err.message;
  } finally {
    button.disabled = false;
    button.textContent = "保存并刷新";
  }
}

async function bootstrapApp() {
  try {
    const r = await fetch("/api/auth/status");
    const st = await r.json();
    authRequired = Boolean(st.auth_required);
    readonlyMode = Boolean(st.readonly);
    updateAuthSettingsButton();
    if (authRequired && !st.authenticated) {
      $("auth-modal").classList.remove("hidden");
      return;
    }
    applyReadonlyUI();
    startApp();
  } catch {
    startApp();
  }
}

function startApp() {
  if (appStarted) return;
  appStarted = true;
  $("auth-modal").classList.add("hidden");
  const initialTab = new URLSearchParams(window.location.search).get("tab");
  const validTabs = new Set(["overview", "strata", "assets", "monitor", "logs", "inventory"]);
  if (initialTab && validTabs.has(initialTab)) {
    switchTab(initialTab);
  }
  loadPresets();
  loadIdleAutomation();
  loadOverviewRecentOutputs(true);
  renderSnippet();
  fetchOverviewOnce();
  connectSSE();
}

async function submitAuth() {
  const token = $("auth-token-input").value;
  const errEl = $("auth-error");
  if (!token) {
    errEl.textContent = "请输入访问口令";
    return;
  }
  const btn = $("btn-auth-unlock");
  btn.disabled = true;
  btn.textContent = "验证中...";
  try {
    const r = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token }),
    });
    const d = await r.json();
    if (!r.ok || !d.ok) throw new Error(d.error || "口令错误");
    errEl.textContent = "";
    $("auth-token-input").value = "";
    await bootstrapApp();
    toast("已解锁控制台", "ok");
  } catch (err) {
    errEl.textContent = err.message;
  } finally {
    btn.disabled = false;
    btn.textContent = "解锁";
  }
}

document.addEventListener("DOMContentLoaded", () => {
  const sidebarToggle = $("btn-sidebar-toggle");
  const sidebarBackdrop = $("sidebar-backdrop");
  if (sidebarToggle) {
    sidebarToggle.addEventListener("click", () => {
      const layout = $("app-layout");
      if (!layout) return;
      if (window.innerWidth <= 780) {
        const opening = !layout.classList.contains("sidebar-mobile-open");
        layout.classList.toggle("sidebar-mobile-open", opening);
        if (sidebarBackdrop) sidebarBackdrop.classList.toggle("hidden", !opening);
      } else {
        layout.classList.toggle("sidebar-collapsed");
      }
    });
  }
  if (sidebarBackdrop) {
    sidebarBackdrop.addEventListener("click", closeMobileSidebar);
  }
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.querySelectorAll("[data-copy-target]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = $(btn.dataset.copyTarget);
      if (target) copyText(target.textContent.trim());
    });
  });

  // Config-driven preset rows
  $("mode-cards").addEventListener("click", (ev) => {
    if (ev.target.closest("a")) return;
    const rs = ev.target.closest("[data-restart]");
    if (rs) {
      ev.stopPropagation();
      doSwitch("restart", rs.dataset.restart);
      return;
    }
    const sw = ev.target.closest("[data-switch-preset]");
    const row = ev.target.closest("[data-preset]");
    if (sw) {
      ev.stopPropagation();
      if (!row || row.classList.contains("disabled")) return;
      doSwitchPreset(sw.dataset.switchPreset);
      return;
    }
    if (!row || row.classList.contains("disabled")) return;
    doSwitchPreset(row.dataset.preset);
  });
  if ($("ov-comfy-thumbs")) {
    $("ov-comfy-thumbs").addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-ov-thumb]");
      if (!btn) return;
      const idx = Number(btn.dataset.ovThumb);
      const it = ovRecentOutputs[idx];
      if (it) showAssetInModal(it);
    });
  }
  if ($("btn-goto-monitor")) {
    $("btn-goto-monitor").addEventListener("click", () => switchTab("monitor"));
  }
  $("btn-stop-all").addEventListener("click", () => doSwitch("stop"));
  $("top-alert-chip").addEventListener("click", () => switchTab("overview"));
  // Playground + snippets
  $("btn-pg-run").addEventListener("click", runPlayground);
  $("pg-image-input").addEventListener("change", (ev) => {
    const f = ev.target.files && ev.target.files[0];
    pgImageDataUrl = null;
    if (!f) { $("pg-image-name").textContent = "未选择图片"; return; }
    if (f.size > 8 * 1024 * 1024) {
      toast("测试图片建议不超过 8 MiB", "error");
      ev.target.value = "";
      $("pg-image-name").textContent = "未选择图片";
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      pgImageDataUrl = String(reader.result || "");
      $("pg-image-name").textContent = f.name;
    };
    reader.readAsDataURL(f);
  });
  document.querySelectorAll("#snippet-tabs [data-snippet]").forEach((btn) => {
    btn.addEventListener("click", () => {
      snippetKind = btn.dataset.snippet;
      document.querySelectorAll("#snippet-tabs [data-snippet]").forEach((b) => b.classList.toggle("active", b === btn));
      renderSnippet();
    });
  });
  $("btn-copy-snippet").addEventListener("click", () => {
    const code = $("snippet-code").textContent;
    if (code && code !== "--") copyText(code);
  });
  // Logs enhancements
  $("log-lines").addEventListener("change", loadLogs);
  $("btn-log-export").addEventListener("click", exportLogsTxt);
  // Automation + desktop notifications
  $("btn-idle-save").addEventListener("click", saveIdleAutomation);
  $("idle-auto-enabled").addEventListener("change", saveIdleAutomation);
  $("notify-enabled").checked = notifyEnabled;
  $("notify-enabled").addEventListener("change", async (ev) => {
    if (ev.target.checked) {
      if (!notifySupported()) {
        toast("当前浏览器不支持桌面通知", "error");
        ev.target.checked = false;
        return;
      }
      let perm = Notification.permission;
      if (perm === "default") {
        try { perm = await Notification.requestPermission(); } catch { perm = "denied"; }
      }
      if (perm !== "granted") {
        toast("浏览器未授权桌面通知", "error");
        ev.target.checked = false;
        notifyEnabled = false;
        localStorage.removeItem("aiNotifyEnabled");
        return;
      }
      notifyEnabled = true;
      localStorage.setItem("aiNotifyEnabled", "1");
      toast("已启用浏览器桌面通知", "ok");
    } else {
      notifyEnabled = false;
      localStorage.removeItem("aiNotifyEnabled");
      toast("已关闭浏览器桌面通知", "info");
    }
  });
  $("btn-notify-test").addEventListener("click", () => {
    if (!notifyEnabled || !notifySupported() || Notification.permission !== "granted") {
      toast("请先勾选并授权浏览器桌面通知", "info");
      return;
    }
    sendDesktopNotification("ai-console 测试通知", "桌面通知工作正常");
  });
  // Strata tuning controls
  $("btn-strata-refresh").addEventListener("click", () => loadStrataConfig(true));
  $("btn-strata-save").addEventListener("click", () => saveStrataConfig(false));
  $("btn-strata-save-restart").addEventListener("click", () => saveStrataConfig(true));
  $("btn-strata-recommend").addEventListener("click", applyStrataRecommend);
  $("btn-strata-unload").addEventListener("click", () => strataVramAction("unload"));
  $("btn-strata-load").addEventListener("click", () => strataVramAction("load"));
  // ComfyUI job controls
  $("btn-comfy-refresh").addEventListener("click", () => { lastComfyJobsFetch = 0; refreshComfyJobs(true); fetchOverviewOnce(); });
  $("btn-comfy-interrupt").addEventListener("click", () => {
    showConfirm({
      title: "确认中断当前生成任务",
      desc: "将立即中断 ComfyUI 正在执行的当前任务，已生成的部分结果可能丢失。",
      okLabel: "中断当前任务",
      onOk: () => comfyAction("/api/comfyui/interrupt", "已中断当前任务"),
    });
  });
  $("btn-comfy-clear").addEventListener("click", () => {
    showConfirm({
      title: "确认清空 ComfyUI 队列",
      desc: "将清空所有排队中的任务（不会中断正在执行的任务）。",
      okLabel: "清空队列",
      onOk: () => comfyAction("/api/comfyui/queue/clear", "已清空排队任务"),
    });
  });
  $("comfy-jobs-table").addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-comfy-cancel]");
    if (!btn) return;
    const jobId = btn.dataset.comfyCancel;
    showConfirm({
      title: "确认取消该任务",
      desc: `将取消任务 ${jobId}（运行中任务会被中断，排队任务会被移出队列）。`,
      okLabel: "取消任务",
      onOk: () => comfyAction(`/api/comfyui/jobs/${encodeURIComponent(jobId)}/cancel`, `已取消任务 ${jobId.slice(0, 8)}...`),
    });
  });
  document.querySelectorAll("#monitor-range-group [data-range]").forEach((btn) => {
    btn.addEventListener("click", () => loadRangeHistory(btn.dataset.range));
  });
  const peakToggle = $("monitor-show-peak");
  if (peakToggle) {
    peakToggle.addEventListener("change", (ev) => {
      monitorShowPeak = Boolean(ev.target.checked);
      if (currentTab === "monitor") renderMonitor();
    });
  }
  const wtTabs = $("mon-wt-tabs");
  if (wtTabs) {
    wtTabs.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-wt-tab]");
      if (!btn) return;
      monitorWorkloadTab = btn.dataset.wtTab;
      wtTabs.querySelectorAll("[data-wt-tab]").forEach((b) => b.classList.toggle("active", b === btn));
      renderMonitorWorkloadTable();
    });
  }
  document.querySelectorAll(".spark-svg").forEach((svg) => attachSparkHover(svg));
  $("btn-goto-logs").addEventListener("click", () => switchTab("logs"));
  $("btn-goto-assets").addEventListener("click", () => switchTab("assets"));
  if ($("btn-svc-goto-assets")) $("btn-svc-goto-assets").addEventListener("click", () => switchTab("assets"));
  if ($("btn-goto-strata")) $("btn-goto-strata").addEventListener("click", () => switchTab("strata"));
  $("btn-refresh-logs").addEventListener("click", loadLogs);
  $("log-unit").addEventListener("change", loadLogs);
  $("log-search").addEventListener("input", debounce(loadLogs, 250));
  $("btn-log-bottom").addEventListener("click", scrollLogsToBottom);
  $("log-output").addEventListener("scroll", () => {
    logStickBottom = isLogNearBottom();
    syncLogBottomButton();
  });
  $("btn-refresh-inv").addEventListener("click", loadInventory);

  // Workflows management events
  $("btn-refresh-workflows").addEventListener("click", loadWorkflows);
  $("wf-search").addEventListener("input", debounce(loadWorkflows, 250));
  $("wf-upload-input").addEventListener("change", (ev) => uploadWorkflowFiles(ev.target.files));
  const wfCard = $("wf-card");
  if (wfCard) {
    wfCard.addEventListener("dragover", (ev) => {
      if (ev.dataTransfer && Array.from(ev.dataTransfer.types || []).includes("Files")) {
        ev.preventDefault();
        ev.stopPropagation();
        wfCard.classList.add("drag-over");
      }
    });
    wfCard.addEventListener("dragleave", (ev) => {
      if (ev.target === wfCard) wfCard.classList.remove("drag-over");
    });
    wfCard.addEventListener("drop", (ev) => {
      const files = ev.dataTransfer && ev.dataTransfer.files;
      if (files && files.length) {
        ev.preventDefault();
        ev.stopPropagation();
        wfCard.classList.remove("drag-over");
        uploadWorkflowFiles(files);
      }
    });
  }
  $("wf-list").addEventListener("click", (ev) => {
    const editBtn = ev.target.closest("[data-wf-edit]");
    if (editBtn) {
      openWorkflowEditor(editBtn.dataset.wfEdit);
      return;
    }
    const delBtn = ev.target.closest("[data-wf-delete]");
    if (delBtn) {
      promptDeleteWorkflow(delBtn.dataset.wfDelete);
      return;
    }
    const renameBtn = ev.target.closest("[data-wf-rename]");
    if (renameBtn) {
      startWorkflowRename(renameBtn.dataset.wfRename);
      return;
    }
    const cancelBtn = ev.target.closest("[data-wf-cancel]");
    if (cancelBtn) {
      cancelWorkflowRename();
      return;
    }
    const saveBtn = ev.target.closest("[data-wf-save]");
    if (saveBtn) {
      const oldPath = saveBtn.dataset.wfSave;
      const row = saveBtn.closest("[data-wf-row]");
      const input = row && row.querySelector("[data-wf-input]");
      submitWorkflowRename(oldPath, input ? input.value : "");
    }
  });
  $("wf-editor-close").addEventListener("click", closeWorkflowEditor);
  $("wf-editor-format").addEventListener("click", formatWorkflowEditor);
  $("wf-editor-save").addEventListener("click", saveWorkflowEditor);
  $("wf-editor-modal").addEventListener("click", (ev) => { if (ev.target === $("wf-editor-modal")) closeWorkflowEditor(); });
  $("wf-list").addEventListener("keydown", (ev) => {
    const input = ev.target.closest("[data-wf-input]");
    if (!input) return;
    if (ev.key === "Enter") {
      ev.preventDefault();
      submitWorkflowRename(input.dataset.wfInput, input.value);
    } else if (ev.key === "Escape") {
      ev.preventDefault();
      cancelWorkflowRename();
    }
  });

  // Image assets events
  $("btn-refresh-assets").addEventListener("click", loadAssets);
  document.querySelectorAll("[data-asset-scope]").forEach((btn) => {
    btn.addEventListener("click", () => {
      assetScope = btn.dataset.assetScope;
      selectedAssetKeys.clear();
      document.querySelectorAll("[data-asset-scope]").forEach((b) => b.classList.toggle("active", b === btn));
      loadAssets();
    });
  });
  $("ast-search").addEventListener("input", debounce(loadAssets, 250));
  $("ast-select-all").addEventListener("click", () => {
    const allSelected = assetItems.length > 0 && assetItems.every((it) => selectedAssetKeys.has(itemKey(it)));
    if (allSelected) {
      selectedAssetKeys.clear();
    } else {
      assetItems.forEach((it) => selectedAssetKeys.add(itemKey(it)));
    }
    renderAssetsGrid();
  });
  // Upload / trash controls
  $("ast-upload-input").addEventListener("change", (ev) => uploadAssetFiles(ev.target.files));
  $("ast-trash-restore").addEventListener("click", () => {
    const visibleMap = new Map(assetItems.map((it) => [itemKey(it), it]));
    const list = Array.from(selectedAssetKeys).map((k) => visibleMap.get(k)).filter(Boolean);
    if (list.length) restoreTrashItems(list);
  });
  $("ast-trash-purge").addEventListener("click", () => {
    const visibleMap = new Map(assetItems.map((it) => [itemKey(it), it]));
    const list = Array.from(selectedAssetKeys).map((k) => visibleMap.get(k)).filter(Boolean);
    if (list.length) promptPurgeTrash(list, false);
  });
  $("ast-empty-trash").addEventListener("click", () => {
    const items = assetItems.slice();
    if (!items.length) { toast("回收站为空", "info"); return; }
    promptPurgeTrash(items, true);
  });
  const assetsPanel = $("tab-assets");
  if (assetsPanel) {
    assetsPanel.addEventListener("dragover", (ev) => {
      if (ev.dataTransfer && Array.from(ev.dataTransfer.types || []).includes("Files")) {
        ev.preventDefault();
        assetsPanel.classList.add("drag-over");
      }
    });
    assetsPanel.addEventListener("dragleave", (ev) => {
      if (ev.target === assetsPanel) assetsPanel.classList.remove("drag-over");
    });
    assetsPanel.addEventListener("drop", (ev) => {
      const files = ev.dataTransfer && ev.dataTransfer.files;
      if (files && files.length) {
        ev.preventDefault();
        assetsPanel.classList.remove("drag-over");
        uploadAssetFiles(files);
      }
    });
  }
  $("ast-batch-zip").addEventListener("click", downloadSelectedZip);
  $("ast-batch-del").addEventListener("click", () => {
    const visibleMap = new Map(assetItems.map((it) => [itemKey(it), it]));
    const list = Array.from(selectedAssetKeys).map((k) => visibleMap.get(k)).filter(Boolean);
    promptDeleteAssets(list);
  });
  $("ast-grid").addEventListener("click", (ev) => {
    const chk = ev.target.closest("[data-ast-chk]");
    if (chk) {
      ev.stopPropagation();
      const k = chk.dataset.astChk;
      if (chk.checked) selectedAssetKeys.add(k);
      else selectedAssetKeys.delete(k);
      const card = chk.closest(".asset-card");
      if (card) card.classList.toggle("selected", chk.checked);
      syncAssetSelectionUI();
      return;
    }
    const delBtn = ev.target.closest("[data-ast-del]");
    if (delBtn) {
      const k = delBtn.dataset.astDel;
      const it = assetItems.find((x) => itemKey(x) === k);
      if (it) promptDeleteAssets([it]);
      return;
    }
    const toInputBtn = ev.target.closest("[data-ast-to-input]");
    if (toInputBtn) {
      const it = assetItems.find((x) => itemKey(x) === toInputBtn.dataset.astToInput);
      if (it) toInputAssets([it]);
      return;
    }
    const restoreBtn = ev.target.closest("[data-ast-restore]");
    if (restoreBtn) {
      const it = assetItems.find((x) => itemKey(x) === restoreBtn.dataset.astRestore);
      if (it) restoreTrashItems([it]);
      return;
    }
    const purgeBtn = ev.target.closest("[data-ast-purge]");
    if (purgeBtn) {
      const it = assetItems.find((x) => itemKey(x) === purgeBtn.dataset.astPurge);
      if (it) promptPurgeTrash([it], false);
      return;
    }
    const thumb = ev.target.closest("[data-ast-preview]");
    if (thumb && !ev.target.closest("a, button")) {
      openAssetPreview(thumb.dataset.astPreview);
    }
  });
  $("modal-close").addEventListener("click", closeAssetPreview);
  $("modal-restore").addEventListener("click", async () => {
    if (!activeModalAsset || activeModalAsset.scope !== "trash") return;
    const item = activeModalAsset;
    await restoreTrashItems([item]);
    closeAssetPreview();
  });
  $("modal-delete").addEventListener("click", () => { if (activeModalAsset) promptDeleteAssets([activeModalAsset]); });
  $("modal-to-input").addEventListener("click", () => { if (activeModalAsset) toInputAssets([activeModalAsset]); });
  $("btn-copy-prompt").addEventListener("click", () => {
    const s = modalMetaData && modalMetaData.summary;
    if (!s) return;
    const text = s.positive || s.negative || "";
    if (text) copyText(text);
  });
  $("asset-modal").addEventListener("click", (ev) => { if (ev.target === $("asset-modal")) closeAssetPreview(); });
  $("confirm-cancel").addEventListener("click", closeConfirmModal);
  $("confirm-ok").addEventListener("click", runConfirmAction);
  $("confirm-modal").addEventListener("click", (ev) => { if (ev.target === $("confirm-modal")) closeConfirmModal(); });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      if (!$("confirm-modal").classList.contains("hidden")) closeConfirmModal();
      else if (!$("wf-editor-modal").classList.contains("hidden")) closeWorkflowEditor();
      else if (!$("asset-modal").classList.contains("hidden")) closeAssetPreview();
      else closeMobileSidebar();
    }
  });

  $("btn-auth-unlock").addEventListener("click", submitAuth);
  $("auth-token-input").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") submitAuth();
  });
  $("btn-auth-settings").addEventListener("click", openAuthSettings);
  $("btn-auth-settings-cancel").addEventListener("click", closeAuthSettings);
  $("btn-auth-settings-save").addEventListener("click", saveAuthSettings);
  $("auth-settings-token-input").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") saveAuthSettings();
  });
  $("auth-settings-modal").addEventListener("click", (ev) => {
    if (ev.target === $("auth-settings-modal")) closeAuthSettings();
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && latestOverview) {
      renderOverview(latestOverview);
      if (currentTab === "monitor" && chartRange !== "3m" && chartRangeStale) {
        loadRangeHistory(chartRange);
      }
    }
  });
  window.addEventListener("resize", debounce(() => {
    if (currentTab === "overview" && latestOverview) renderOverview(latestOverview);
  }, 180));
  bootstrapApp();
});
