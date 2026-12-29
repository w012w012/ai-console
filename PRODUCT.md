# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- **Primary user**: Single workstation owner / home-lab administrator operating a local or LAN-connected Linux GPU host (plus `AI_CONSOLE_MOCK=1` local development/preview on macOS or Windows).
- **Job to be done**: Safely switch mutually exclusive AI workloads on a single GPU, tune runtime parameters, manage ComfyUI workflows and generated media, monitor multi-tier hardware/inference telemetry, and diagnose issues without dropping into SSH or juggling multiple tools.
- **Optional guarded modes**: `AI_CONSOLE_TOKEN` protects `/api/*` and SSE streams when exposed beyond a trusted LAN; `AI_CONSOLE_READONLY=1` disables state-mutating actions for observation-only access.

## Product Purpose

Provide a self-contained, lightweight web control console (`AI Console`) that unifies single-GPU workload scheduling, service control, inference/generation asset management, and multi-tier telemetry retention so one operator can run, observe, and troubleshoot local AI infrastructure from a single browser tab.

## Positioning

A zero-frontend-build (`FastAPI + Uvicorn + vanilla HTML/CSS/JS + SQLite WAL`), single-process workstation console built around **hardware-verified mutually exclusive GPU scheduling** (confirming process termination and VRAM release before starting the next engine, with early-stop `journalctl` crash diagnostics) and an **end-to-end Strata + ComfyUI operational loop**—replacing multi-component stacks (Prometheus/Grafana + SSH + separate web UIs) with zero Node/bundler or database server overhead.

## Operating Context

- **Runtime environments**:
  - Production Linux GPU hosts running `systemd` services (configured via `.env` and `presets.json`, with minimal `sudoers` `NOPASSWD` rules for `systemctl start/stop/restart`).
  - Local `AI_CONSOLE_MOCK=1` preview/test mode (`uvicorn app:app`) requiring no GPU, `nvidia-smi`, or `systemd`, backed by `data/mock-comfy/`.
- **Core workflows**:
  1. Switching active GPU mode (`Strata` presets / `ComfyUI` / stop all) and configuring idle auto-stop and browser notifications.
  2. Tuning whitelisted Strata parameters, hot-unloading/loading VRAM, inspecting live inference metrics, and testing OpenAI/Anthropic-compatible endpoints with copyable SDK snippets.
  3. Editing, renaming, uploading, and trashing ComfyUI JSON workflows; triaging `output/` and `input/` media with embedded PNG/MP4 metadata inspection, streaming ZIP download, and 7-day trash recovery.
  4. Auditing `3m` (2s in-memory), `1h`/`6h`/`24h` (15s SQLite), and `7d`/`30d` (5m SQLite) hardware and AI workload telemetry, plus exporting CSV/JSON.
  5. Filtering and exporting `systemd` / engine / kernel logs and inspecting model weight & disk allocation.

## Capabilities and Constraints

- **Confirmed 6-module architecture**:
  1. 调度总览 (`overview`)
  2. Strata 与接口 (`strata`)
  3. ComfyUI 工作流与媒体 (`assets`)
  4. 性能监控 (`monitor`)
  5. 日志中心 (`logs`)
  6. 模型与磁盘 (`inventory`)
- **Binding technical & product constraints**:
  - **Zero frontend build pipeline**: Serve `static/index.html`, `static/styles.css`, and `static/app.js` directly as vanilla HTML/CSS/JS via FastAPI; do not introduce Node/npm/bundler build steps.
  - **API & SSE compatibility**: Preserve existing `/api/*` endpoints and the `/api/events` SSE (`init` full snapshot + incremental `tick` deep-merge) contract.
  - **Language**: Simplified Chinese (`zh-CN`) UI copy and documentation.
  - **Information architecture**: Keep the `AI Console` brand mark and the 6-module navigation structure intact while allowing UX/UI improvements within modules.
  - **Generalize hardware/model assumptions**: Replace or generalize hardcoded hardware/model labels in static templates (such as `turing-unlock` / `FP16 已解锁 · 107.6 TF` defaults or fixed `Qwen4` labels) so UI copy reflects live detected hardware and `presets.json` configuration across generic GPU hosts.
  - **Safety guardrails**: Maintain path-escape (`Path.resolve()`) validation, same-origin CSRF checks on mutations, config parameter whitelisting, 7-day trash protection, and `AI_CONSOLE_READONLY=1` enforcement.
- **Open / undecided**:
  - Explicit mobile responsive priority and formal WCAG conformance target have not yet been established.

## Brand Commitments

- **Name**: `AI Console` (visual brand mark and primary header) with Simplified Chinese subtitle/title (`AI 算力 & 模型调度台` / `ai-console`).
- **Voice & terminology**: Pragmatic, high-clarity Simplified Chinese operational prose paired with exact technical identifiers (`VRAM`, `Strata`, `ComfyUI`, `TTFT`, `tok/s`, `NVMe`, `Swap`, `systemd`).
- **Existing brand asset**: Geometric processor/chip SVG mark in `static/index.html` (used as favicon and sidebar brand mark).
- **Pinned visual reference**: User-supplied reference screenshots (`2.jpg` and `22.png` in repo root) establishing a crisp light-mode monochrome engineering aesthetic (cool off-white ground, pure white hairline-bordered cards, ink-black primary actions, tabular telemetry numerals, and restrained semantic green status cues) with a hybrid layout (`22.png` grouped left sidebar + clean topbar/KPIs + `2.jpg` bottom two-column multi-preset exclusive schedule list and ComfyUI queue/recent outputs), applied uniformly across all 6 modules and modals.

## Evidence on Hand

- **Documentation & configuration**: `README.md`, `docs/CONFIGURATION.md`, `.env.example`, `presets.json`
- **Deployment templates**: `deploy/ai-console.service`, `deploy/strata-qwen4.service`, `deploy/strata-glimmer.service`, `deploy/sudoers.example`, `deploy/sync-to-server.sh`
- **Mock demo assets & workflows**: `data/mock-comfy/` (`input/`, `output/`, `user/`)
- **Application source**: `app.py`, `config.py`, `controller.py`, `telemetry.py`, `storage.py`, `assets.py`, `strata_client.py`, `comfy_ws.py`, `playground.py`, `presets.py`, `mock_state.py`, `static/index.html`, `static/styles.css`, `static/app.js`
- **Automated tests**: `tests/test_api.py`, `tests/test_assets.py`, `tests/test_controller.py`, `tests/test_telemetry.py`
- **Absences (do not fabricate)**: No external user testimonials, case studies, press quotes, or third-party benchmarks exist.

## Product Principles

1. **Zero-OOM Mutual Exclusion First**: Switching workloads must always verify real process exit and VRAM release, and surface crash logs immediately when startup fails.
2. **Single-Process Lightweight Footprint**: Keep backend, storage, and frontend self-contained with zero build pipeline or external infrastructure dependencies.
3. **Truthful Telemetry Over Hardcoded Assumptions**: Display live measured metrics, active presets, and authentic mock simulations rather than static single-machine assumptions.
4. **Operational Safety by Default**: Guard every destructive or mutating workflow with path checks, same-origin checks, parameter whitelisting, trash recovery, and optional token/readonly controls.
5. **Preserve the 6-Module Mental Model**: Evolve usability and clarity inside the established 6-tab structure without breaking API contracts or operator muscle memory.
