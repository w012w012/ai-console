---
name: "AI Console"
description: "Single-GPU workstation scheduling, telemetry, workflow, and log console in a precision monochrome engineering aesthetic."
colors:
  primary: "#111827"
  primary-hover: "#1f2937"
  telemetry-cobalt: "#2563eb"
  telemetry-cobalt-soft: "#eff6ff"
  status-emerald: "#10b981"
  status-emerald-soft: "#ecfdf5"
  status-emerald-text: "#047857"
  status-amber: "#d97706"
  status-amber-soft: "#fffbeb"
  status-amber-text: "#92400e"
  alert-crimson: "#dc2626"
  alert-crimson-soft: "#fef2f2"
  alert-crimson-text: "#b91c1c"
  alabaster-ground: "#f8f9fa"
  rail-surface: "#fafafa"
  paper-surface: "#ffffff"
  well-soft: "#f4f4f5"
  well-muted: "#f9fafb"
  hairline-border: "#e4e4e7"
  border-strong: "#d4d4d8"
  ink-primary: "#09090b"
  ink-secondary: "#27272a"
  ink-muted: "#52525b"
  terminal-slate: "#111827"
  terminal-ink: "#e4e4e7"
typography:
  headline:
    fontFamily: '-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", "Segoe UI", Roboto, sans-serif'
    fontSize: "22px"
    fontWeight: 700
    lineHeight: 1.25
    letterSpacing: "-0.025em"
  kpi-metric:
    fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace'
    fontSize: "21px"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "-0.025em"
    fontFeature: "tnum"
  stat-metric:
    fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace'
    fontSize: "19px"
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: "-0.02em"
    fontFeature: "tnum"
  brand-title:
    fontFamily: '-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", "Segoe UI", Roboto, sans-serif'
    fontSize: "15px"
    fontWeight: 700
    lineHeight: 1.25
    letterSpacing: "-0.02em"
  card-title:
    fontFamily: '-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", "Segoe UI", Roboto, sans-serif'
    fontSize: "14px"
    fontWeight: 600
    lineHeight: 1.4
  body:
    fontFamily: '-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", "Segoe UI", Roboto, sans-serif'
    fontSize: "13.5px"
    fontWeight: 400
    lineHeight: 1.5
  control:
    fontFamily: '-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", "Segoe UI", Roboto, sans-serif'
    fontSize: "12.5px"
    fontWeight: 600
    lineHeight: 1.4
  label:
    fontFamily: '-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", "Segoe UI", Roboto, sans-serif'
    fontSize: "12px"
    fontWeight: 500
    lineHeight: 1.4
  code:
    fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace'
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.55
    fontFeature: "tnum"
rounded:
  sm: "7px"
  control: "8px"
  group: "9px"
  md: "10px"
  lg: "12px"
  modal: "14px"
  pill: "999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  grid: "14px"
  lg: "16px"
  section: "22px"
  xl: "24px"
  page-bottom: "40px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.paper-surface}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    padding: "6px 13px"
  button-primary-hover:
    backgroundColor: "{colors.primary-hover}"
  button-ghost:
    backgroundColor: "{colors.paper-surface}"
    textColor: "{colors.ink-primary}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    padding: "6px 12px"
  button-ghost-hover:
    backgroundColor: "{colors.well-soft}"
  button-danger-outline:
    backgroundColor: "{colors.paper-surface}"
    textColor: "{colors.alert-crimson-text}"
    typography: "{typography.label}"
    rounded: "{rounded.control}"
    padding: "6px 12px"
  button-danger-outline-hover:
    backgroundColor: "{colors.alert-crimson-soft}"
  upload-button:
    backgroundColor: "{colors.paper-surface}"
    textColor: "{colors.ink-primary}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    padding: "6px 12px"
  input-control:
    backgroundColor: "{colors.paper-surface}"
    textColor: "{colors.ink-primary}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    padding: "6px 10px"
  segmented-control:
    backgroundColor: "{colors.well-soft}"
    textColor: "{colors.ink-muted}"
    typography: "{typography.label}"
    rounded: "{rounded.group}"
    padding: "3px"
  segmented-control-active:
    backgroundColor: "{colors.paper-surface}"
    textColor: "{colors.ink-primary}"
    rounded: "6px"
    padding: "5px 11px"
  sidebar-nav-item:
    backgroundColor: "transparent"
    textColor: "{colors.ink-secondary}"
    typography: "{typography.body}"
    rounded: "{rounded.control}"
    padding: "8px 10px"
  sidebar-nav-item-active:
    backgroundColor: "{colors.paper-surface}"
    textColor: "{colors.ink-primary}"
  status-chip:
    backgroundColor: "{colors.paper-surface}"
    textColor: "{colors.ink-secondary}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "4px 11px"
  kpi-card:
    backgroundColor: "{colors.paper-surface}"
    textColor: "{colors.ink-primary}"
    typography: "{typography.kpi-metric}"
    rounded: "{rounded.lg}"
    padding: "14px 16px"
  mode-preset-row:
    backgroundColor: "{colors.paper-surface}"
    textColor: "{colors.ink-primary}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "11px 13px"
  mode-preset-row-active:
    backgroundColor: "{colors.well-muted}"
---

# Design System: AI Console

## Overview

**Creative North Star: "The Precision Monochrome Bench"**

AI Console is built for an engineer operating a single-GPU workstation in daylight or lab lighting, where scanning live VRAM headroom, thermal margins, and exclusive workload state must take under a second. The interface strips away decorative gradients and saturated SaaS card chrome in favor of a cool alabaster canvas, crisp white hairline-bordered containers, and carbon-ink controls.

Every visual element serves operational clarity: primary actions claim carbon-black solids, tabular monospace numerals anchor KPI strips and progress bars, and restrained semantic hues appear only when live state, telemetry curves, or threshold warnings require immediate attention. Dark terminal slate is reserved exclusively for logs, code snippets, JSON editing, and dark media framing.

**Key Characteristics:**
- Daylight alabaster ground (#f8f9fa) paired with pure white (#ffffff) hairline-bordered panels (1px solid #e4e4e7).
- Carbon-ink primary actions (#111827) and near-black metric numerals (#09090b) instead of colored marketing chrome.
- Tabular monospace telemetry readouts (21px KPI metrics, 19px host stats) balanced by Simplified Chinese system-sans labels (12px–14px).
- Restrained semantic accents—emerald for live SSE and active services, cobalt for VRAM and active execution curves, amber for warnings, crimson for alerts and destructive confirmation.
- Consistent inline SVG iconography (1.75–1.8 stroke weight) with zero emoji glyphs, eyebrow kickers, or nested decorative card grids.

## Colors

A light-mode monochrome neutral architecture where carbon ink drives hierarchy and semantic hues are rationed strictly to telemetry curves, live state indicators, and alerts.

### Primary

- **Carbon Ink** (`#111827`): Solid fill for primary actions (`.btn-primary`), active brand mark badge, active mode icon box, active mode border, keyboard focus rings, dark tooltip surfaces, and toast notifications.
- **Carbon Hover** (`#1f2937`): Subtle tonal lift on hovered primary actions.

### Secondary

- **Telemetry Cobalt** (`#2563eb` / soft `#eff6ff`): Live VRAM percentage curve on Overview, GPU power and decode speed curves on Monitor, VRAM progress bar fill, and in-progress job tags.
- **Status Emerald** (`#10b981` / soft `#ecfdf5` / text `#047857`): Connected `SSE 2s` heartbeat dot, active running service dot, GPU compute utilization bar, live Strata inference banner, and success badges/toasts.
- **Warning Amber** (`#d97706` / soft `#fffbeb` / text `#92400e`): Loading state dot, thermal warning temperature pills (`>= 72°C`), readonly indicator, pending job tags, Swap/NVMe warning cards, and VRAM low-free-space threshold annotations (`#b45309` line with `#92400e` label).
- **Alert Crimson** (`#dc2626` / soft `#fef2f2` / text `#b91c1c`): Global threshold alert bar, conflict status pill, destructive outline text, solid destructive confirmation CTA, GPU thermal threshold labels (`#b91c1c`), and failed/trash status badges.

### Neutral

- **Alabaster Ground** (`#f8f9fa`): Page canvas beneath all workspace modules.
- **Rail Surface** (`#fafafa`): Persistent left navigation sidebar background separated by a right `1px` hairline.
- **Paper Surface** (`#ffffff`): Primary cards, modals, active sidebar nav item, active segmented button, and text inputs.
- **Soft Well** (`#f4f4f5`): Progress bar tracks, segmented control outer wells, hardware pill, neutral badges, and secondary hover fills.
- **Muted Well** (`#f9fafb`): Nested ComfyUI queue box, active mode row ground, table headers, workflow rows, sparkline chart ground, and modal metadata panel.
- **Hairline & Strong Borders** (`#e4e4e7` / `#d4d4d8`): `1px` structural hairline around cards and dividers (`#e4e4e7`), stepping up to `#d4d4d8` on interactive button outlines, inputs, active status pills, and scrollbars.
- **Ink Ramp** (`#09090b` / `#27272a` / `#52525b`): Primary ink (`#09090b`) for titles and KPI values, secondary ink (`#27272a`) for body controls and nav items, muted ink (`#52525b`) for labels, breadcrumbs, and axis captions.
- **Terminal Slate** (`#111827` / `#e4e4e7`): High-contrast dark surface for live logs, SDK code snippets, workflow JSON editor, and lightbox media framing.

### Named Rules

**The Ink-over-Chrome Rule.** Primary actions and focal brand markers stay in #111827 carbon ink rather than cobalt or emerald fills; colored surfaces (#eff6ff, #ecfdf5, #fffbeb, #fef2f2) are reserved for read-only telemetry state, never primary call-to-action buttons.

**The Restrained Signal Rule.** Saturated emerald, cobalt, amber, and crimson appear only when conveying machine telemetry, active execution state, or destructive consequence—never as decorative card borders or idle badges.

**The Terminal Inversion Rule.** Dark #111827 containers with #e4e4e7 ink are restricted strictly to code, raw logs, JSON editing, and dark media viewports so the light workbench remains uninterrupted.

## Typography

**Display / Body / Label-Mono Fonts:** System CJK + Latin sans (`-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", "Segoe UI", Roboto, sans-serif`) paired with tabular `ui-monospace` (`SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace` with `font-variant-numeric: tabular-nums`) for all hardware readouts, timestamps, ports, and code. Because AI Console is an `Operate`-mode workstation console, it omits oversized marketing display tiers and opens directly at a crisp `22px` page title.

### Hierarchy

- **Headline** (`700`, `22px`, `line-height: 1.25`, `-0.025em`): Module `<h1>` page titles (`.page-title`).
- **KPI Metric** (`700`, `21px` mono tabular-nums, `line-height: 1.2`, `-0.025em`): Primary four-card telemetry values on Overview (`.kpi-val`).
- **Stat Metric** (`700`, `19px` mono tabular-nums, `line-height: 1.3`, `-0.02em`): Secondary host detail card and Monitor KPI readouts (`.stat-val`).
- **Brand Title** (`700`, `15px`, `line-height: 1.25`, `-0.02em`): Sidebar `AI Console` header mark (`.brand-title`).
- **Card Title** (`600`, `14px`, `line-height: 1.4`): Panel headers, service titles, and section subheads (`.card-title`, `.inv-head`, `.svc-name`).
- **Body** (`400`, `13.5px`, `line-height: 1.5`): Default document body, modal confirmation descriptions, and form context.
- **Navigation & Mode Title** (`500`–`600`, `13px`, `line-height: 1.4`): Sidebar nav items, breadcrumbs, section titles, and mode preset titles.
- **Control & Subcopy** (`500`–`600`, `12.5px`, `line-height: 1.4`): Buttons, inputs, page subtitles, active summary strip, and alert cards.
- **Label & Meta** (`500`–`600`, `12px`, `line-height: 1.4`): Muted field labels, KPI headers/footers, segmented tabs, table headers, status chips, and badges.
- **Code & Logs** (`400`, `12px` mono tabular-nums, `line-height: 1.55`): Live log preformatted view, copyable SDK snippets, and workflow JSON editor.

### Named Rules

**The Tabular Telemetry Rule.** Every numeric readout that updates across 2-second SSE ticks (VRAM GiB/MiB, wattage, clock MHz, tok/s, percentages, timestamps, and table numbers) must use tabular monospace numerals (font-variant-numeric: tabular-nums) so digits never jitter horizontally between ticks.

**The 12px Legibility Floor Rule.** All UI labels, badges, metadata lines, and chart captions maintain a 12px minimum floor (0.75rem) in Simplified Chinese and Latin copy; sub-12px annotations are prohibited in interface controls.

## Layout

AI Console uses a persistent two-region application shell (`display: flex; min-height: 100vh`) built for dense single-screen scanning without horizontal scroll.

- **Shell Anatomy:** A sticky `232px` left sidebar rail (`--sidebar-w: 232px`) collapses cleanly on desktop (`width: 0`) and converts to an off-canvas slide-over drawer at `<= 780px`. The right workspace column hosts a sticky `52px`-min-height translucent topbar (`rgba(255, 255, 255, 0.94)` with `backdrop-filter: blur(8px)`) and a `1320px` max-width main content container padded `22px 24px 40px` (`16px 14px 32px` on mobile).
- **Grid System & Rhythm:** Equal-width CSS grids enforce visual alignment across modules using a consistent `14px` grid gap: `.grid-4` for the four Overview and Monitor KPI cards, `.grid-2` for the Overview dual-column scheduler/ComfyUI split, Monitor chart pairs, and Inventory panels, and `.grid-3` for tri-column metric bars (`ov-telemetry-bars`). Asset media cards use an auto-filling grid (`repeat(auto-fill, minmax(252px, 1fr))` with `14px` gap).
- **Breakpoints:**
  - `1100px` (Tablet): `.grid-4` drops to 2 columns, `.ov-bottom-grid` and `.api-grid` stack to 1 column, and `.hw-pill` hides to keep topbar status readable.
  - `780px` (Mobile): Sidebar becomes fixed off-canvas (`232px` drawer with backdrop), breadcrumb group hides, `.page-head` stacks vertically (`flex-direction: column; align-items: stretch; gap: 12px;`), topbar status pill truncates to `175px` max-width without rate suffix, `.ov-spark-svg` constrains height to `160px` alongside responsive `viewBox` sizing, and all multi-column grids, modal bodies, and mode rows stack vertically.

## Elevation & Depth

Surface hierarchy relies on hairline boundaries and subtle ground shifts (`#f8f9fa` → `#ffffff` → `#f9fafb`) rather than heavy drop shadows. Flat inline panels (such as `.comfy-status-box` and `.strata-engine-box`) use `#f9fafb` recessed fills inside `#ffffff` cards without stacked elevation.

**Shadow Vocabulary:**
- **Card Grounding (`--shadow`):** `0 1px 2px rgba(9, 9, 11, 0.03)` — whisper-light separation on `.card`, active `.nav-item`, and active `.seg-btn`.
- **Hover Micro-Lift (`--shadow-hover`):** `0 2px 6px rgba(9, 9, 11, 0.05)` — subtle elevation step reserved for interactive hover surfaces.
- **Chart Tooltip:** `0 8px 20px rgba(9, 9, 11, 0.22)` — dark `#111827` floating telemetry readout.
- **Toast Pill:** `0 10px 28px rgba(9, 9, 11, 0.22)` — top-centered transient confirmation pill.
- **Mobile Drawer:** `0 20px 40px rgba(9, 9, 11, 0.16)` — off-canvas sidebar shadow at `<= 780px`.
- **Modal Backdrop Dialog (`--shadow-modal`):** `0 24px 48px rgba(9, 9, 11, 0.18)` — centered modal cards above `rgba(9, 9, 11, 0.56)` blurred scrim.

### Named Rules

**The Hairline First Rule.** Cards and containers earn separation through 1px solid #e4e4e7 borders and tonal surface contrast first; box-shadow stays at 2%–5% opacity for static surfaces and steps up only on overlays (tooltips, toasts, drawers, modals).

**The Recessed Inner Well Rule.** Subordinate regions placed inside a #ffffff card (queue progress boxes, sparkline plots, KV summary boxes, workflow rows) drop to #f9fafb with 1px solid #e4e4e7 borders instead of casting shadows as nested elevated cards.

## Shapes

AI Console uses a disciplined nested corner-radius progression paired with uniform `1px` crisp strokes:

- **Radius Progression:** `7px` on compact `.btn-sm` actions, brand badge (`28×28`), and parameter inputs; `8px` on standard buttons, `.input-ctl` fields, `.nav-item` rows, `.mode-icon-box` (`34×34`), and chart frames; `9px` on `.range-group` / `.asset-tabs` / `.snippet-tabs` segmented wells (hosting `6px` active pills); `10px` on inner list rows (`.mode-row`, `.wf-row`, `.inv-row`), banners, and status boxes; `12px` on primary `.card` and `.asset-card` shells; `14px` on `.modal-card` dialogs; and `999px` full pill rounding on status chips, progress tracks (`5px`–`6px` height), timeline bars (`10px` height), and toast alerts.
- **Border & Icon Geometry:** Default borders are `1px solid #e4e4e7`, stepping to `1px solid #d4d4d8` on interactive outlines and `1px`–`1.5px solid #111827` for active mode selection and selected media cards. All icons are inline geometric SVGs (`13px`–`16px`, `stroke-width: 1.75`–`2`, `stroke-linecap: round`, `stroke-linejoin: round`) in `currentColor`.

## Components

### Buttons
Crisp, low-height (`~30px`–`32px`) rectangular controls with `8px` corners (`7px` for `.btn-sm`) and `140ms` exponential ease-out (`cubic-bezier(0.22, 1, 0.36, 1)`) color transitions.
- **Primary (`.btn-primary`):** Fill `#111827`, text `#ffffff`, `1px solid #111827`, padding `6px 13px`, `12.5px` semibold. Hover shifts to `#1f2937`; disabled drops to `0.45` opacity (`cursor: not-allowed`).
- **Secondary Ghost (`.btn-ghost`):** Fill `#ffffff`, text `#09090b`, `1px solid #d4d4d8`, padding `6px 12px`, `12.5px` medium. Hover shifts fill to `#f4f4f5` and border to `#a1a1aa`; stop variant (`.btn-stop`) shifts hover to `#fef2f2` / `#b91c1c` / `#fca5a5`.
- **Danger Outline (`.btn-danger-outline`) & Solid (`.btn-danger-solid`):** Outline pairs `#ffffff` fill with `#b91c1c` text and `#fecaca` border (`6px 12px`, `12px` semibold), tinting to `#fef2f2` on hover; modal solid confirmation uses `#dc2626` fill (`#b91c1c` hover) with `#ffffff` text (`7px 14px`).
- **Upload Trigger (`.upload-btn` + `.sr-only`):** Label-wrapped file upload controls style as `.btn-primary` or `.btn-ghost` (`position: relative; display: inline-flex; align-items: center;`), hide the native `<input type="file">` visually via `.sr-only` instead of `hidden` so keyboard Tab reaches it, and render a `2px solid #111827` focus ring via `:focus-within`.
- **Focus & Active:** Every button retains a `2px solid #111827` `:focus-visible` outline (`outline-offset: 2px`) and subtle active press feedback.

### Chips & Badges
Compact pill (`999px`) and tag (`6px`) readouts encoding live connection, hardware, and task status.
- **Topbar Status Pill (`.status-pill`):** `#ffffff` fill, `1px solid #e4e4e7` (`#d4d4d8` when a workload is active, `#fecaca` + `#fef2f2` on conflict), `999px` radius, `4px 11px` padding, `12px` text with a `7px` status dot (`#a1a1aa` idle, `#10b981` live) and `.mono` `SSE 2s` suffix.
- **Mini Badges & Temperature Pills (`.mini-badge`, `.temp-pill`):** `6px` radius, `2px 7px`–`8px` padding, `12px` semibold in semantic pairs (`green`, `blue`, `neutral`, `warn`, `trash`, `output`, `input`). `.temp-pill` flips to `#fffbeb` / `#92400e` / `#fde68a` at `>= 72°C`.

### Cards
Clean white structural containers (`#ffffff`, `1px solid #e4e4e7`, `12px` radius, `--shadow`) framing metrics, charts, and panels.
- **KPI Card (`.kpi-card`):** `14px 16px` padding, `8px` vertical gap: icon + `12px` muted label row with right-aligned metric badge/percentage, `21px` bold `.mono` primary figure, optional `5px` pill progress bar (`#f4f4f5` track with `#111827` / `#2563eb` / `#10b981` fill), and `12px` truncated footer context.
- **Asset Card (`.asset-card`):** Media-first `188px` `#f4f4f5` preview stage (`1px` bottom border, top-left selection checkbox, top-right semantic badges) above `11px 13px 13px` metadata and equal-width action row; selected state switches border to `1.5px solid #111827` with `0 0 0 2px rgba(17, 24, 39, 0.12)` ring.

### Inputs & Segmented Controls
Hairline-framed form inputs and recessed segmented tab tracks matching control height.
- **Input Control (`.input-ctl`):** `#ffffff` surface, `#09090b` text, `1px solid #d4d4d8`, `8px` radius, `6px 10px` padding, `12.5px`. Hover darkens border to `#a1a1aa`; `:focus:not(:focus-visible)` suppresses mouse outlines while retaining a `#111827` border, and `:focus-visible` draws `outline: 2px solid #111827; outline-offset: 1px; border-color: #111827;`.
- **Segmented Control (`.range-group`, `.asset-tabs`, `.snippet-tabs`):** `#f4f4f5` outer well (`1px solid #e4e4e7`, `9px` radius, `3px` padding) containing `.seg-btn` items (`6px` radius, `5px 11px`, `12px` semibold `#52525b`); active tab switches to `#ffffff` surface, `#09090b` text, and `--shadow`.

### Navigation (Sidebar & Topbar)
Grouped single-click rail navigation paired with a sticky live telemetry topbar.
- **Sidebar Item (`.nav-item`):** Full-width flex button (`8px 10px`, `8px` radius, `13px`, `#27272a`, `9px` gap with `16×16` SVG icon) under `12px` semibold `.nav-group` headers (`算力调度`, `监控审计`, `系统资产`). Hover fills `#f4f4f5`; active switches to `#ffffff` fill, `1px solid #e4e4e7` border, `#09090b` semibold text, and `--shadow`.
- **Sticky Topbar (`.topbar`):** `52px` min-height, `8px 24px` padding, `rgba(255, 255, 255, 0.94)` + `blur(8px)` with `1px solid #e4e4e7` bottom rule, housing the `32×32` sidebar toggle `.icon-btn`, group/page breadcrumb, `.hw-pill`, mode/alert chips, and live SSE status pill.

### Modals, Drawers & Toasts
High-contrast overlay surfaces anchored by darkened backdrop scrims.
- **Modals (`.modal-card`):** `14px` radius, `#ffffff` fill, `1px solid #e4e4e7`, `--shadow-modal`, `16px 18px` padding over `rgba(9, 9, 11, 0.56)` blurred backdrop (`460px` confirm/auth max-width, `920px` lightbox/JSON editor max-width).
- **Toasts (`.toast`):** Top-centered `999px` pill (`8px 16px`, `12.5px` medium) in `#111827` (info), `#047857` (ok), or `#b91c1c` (error) with `0 10px 28px rgba(9, 9, 11, 0.22)`.

### Exclusive Mode Preset Row (Signature Component)
Config-driven workload switcher row (`.mode-row`) representing mutually exclusive GPU presets (`presets.json`).
- **Anatomy:** `10px` radius, `11px 13px` padding, `12px` gap, `#ffffff` background, `1px solid #e4e4e7` border. Left houses a `34×34` icon box (`8px` radius, `#f4f4f5` fill, `#27272a` `16×16` SVG) beside a three-part text stack: bold `13.5px` `.mode-name` title, wrapping `12px` `.mode-desc` (`white-space: normal; line-height: 1.4;`), and `12px` `.mono` `.mode-meta` line (`margin-top: 2px;`) for `:port` and estimated VRAM. Right displays a `6px` state dot + label (`待机`, `运行中` `#047857`, `加载中` `#92400e`) and `btn-sm` action (`切换` ghost when idle; `打开界面` primary + `重启` ghost when active).
- **States:** Hover shifts background to `#f9fafb` and border to `#d4d4d8`; active preset applies `1px solid #111827` border, `#f9fafb` fill, and inverts `.mode-icon-box` to `#111827` fill with `#ffffff` SVG; transitioning/readonly state sets `0.55` opacity and `pointer-events: none`.

### Real-Time Dual-Series Telemetry Chart (Signature Component)
Interactive inline SVG time-series plot (`.ov-spark-svg`, `.spark-svg`) paired with a tri-column progress bar footer.
- **Anatomy:** White `#ffffff` (`#f9fafb` on Monitor) plot surface inside `1px solid #e4e4e7` (`8px` radius). Overview uses three equal-width/equal-height cards (chart / mode scheduler / ComfyUI queue); the chart flex-fills its card height (minimum `140px`) via responsive `data-responsive="1"` `viewBox` measurement, while Monitor charts use a fixed `136px` height. Dashed `#e4e4e7` gridlines, solid `#2563eb` VRAM curve with `10%` fill area, dashed `#71717a` GPU temperature curve, high-contrast `#b91c1c` / `#92400e` Monitor threshold indicators, interactive crosshair scrubber, and `#111827` floating tooltip.

## Do's and Don'ts

### Do:
- **Do** keep primary workspace canvases in #f8f9fa, cards in #ffffff, and structural hairlines at 1px solid #e4e4e7 across all six console modules.
- **Do** style every primary CTA (打开 Strata UI, 保存并重启, 发送测试, 打包下载, 解锁) in solid #111827 with #ffffff text and 8px radius (6px 13px padding).
- **Do** apply tabular monospace numerals (font-variant-numeric: tabular-nums) to every live telemetry figure, percentage, table cell, clock timestamp, and port identifier.
- **Do** represent icons exclusively with crisp inline 1.75–1.8 stroke SVGs colored via currentColor.
- **Do** keep all UI labels, status pills, table headers, and metadata text at or above 12px, and preserve a visible 2px solid #111827 focus ring (:focus-visible / :focus-within) on every button, link, tab, upload label, and input.

### Don't:
- **Don't** introduce saturated SaaS hero gradients, glowing zero-offset shadows, or nested elevated cards inside #ffffff containers (rely on #f9fafb recessed wells with 1px borders).
- **Don't** hardcode single-machine GPU names, clock claims, or fixed model labels into static HTML; bind hardware summaries and preset rows to live telemetry and presets.json.
- **Don't** use Unicode emoji glyphs as service icons, status badges, or alert markers, and don't add eyebrow kickers or 01 / 02 section numbers above headings.
- **Don't** suppress keyboard focus outlines (:focus-visible / :focus-within) with unconditional outline: none on inputs, upload triggers, or buttons.
- **Don't** introduce external JS bundlers, CSS frameworks, or dark-mode chrome outside log, code, JSON editor, and lightbox media framing (#111827).
