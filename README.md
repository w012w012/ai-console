# AI 工作站控制台 (`ai-console`)

面向本地 / 局域网 GPU AI 工作站的轻量级 Web 控制台，采用 **FastAPI + Uvicorn + 原生 HTML/CSS/JS**，无前端构建依赖。支持在同一张显卡上对 **Strata LLM 对话/推理引擎** 与 **ComfyUI 图像/视频生成** 进行互斥显存调度、参数调优、工作流与媒体管理、多级持久化性能监控及日志审计。

> **开箱即用**：内置 `AI_CONSOLE_MOCK=1` 仿真模式与样例媒体库（`data/mock-comfy/`），无需 GPU 或 Linux `systemd` 即可在 macOS / Windows / 任意主机上直接运行完整界面与测试。

---

## 核心功能（6 个页面）

1. **调度总览**
   - CPU / RAM / Swap / 磁盘 / 宿主信息卡片与实时 GPU 显存、功耗、温度、SM 频率、计算利用率。
   - **互斥模式切换**（基于 `presets.json`）：切换 Strata LLM、ComfyUI 或全部停机；切换停止时校验进程与显存真正释放，服务启动崩溃时早停并展示 `journalctl` 日志；支持前端锁互斥与二次确认。
   - **ComfyUI 任务进度与控制**：汇总运行/排队列表、WebSocket 节点步数进度、中断当前任务、清空队列与单任务取消。
   - **自动化与通知**：可配置的空闲自动停机策略（持久化至 SQLite）与浏览器桌面通知。
2. **Strata 与接口**
   - **运行调优与显存控制**：白名单修改 Strata 参数（`vram_reserve_mib`、`mtp`、`sampling.*`、`conversation_cache_gb` 等）、默认采样配置以及热卸载/热加载模型（后端 `httpx` 无 `Origin` 转发）。
   - **实时推理监控 & API 测试台**：实时展示 Prefill/Decode 速度、专家缓存命中率、MTP 接受率、PCIe 回退占比；内置流式测速测试台（支持图文多模态）与 `curl` / OpenAI Python SDK / Claude Code 接入片段一键复制。
3. **ComfyUI 工作流与媒体**
   - **工作流管理**（`user/default/workflows/*.json`）：支持列表搜索、在线 JSON 格式化编辑与原子保存、快捷内联改名、上传（自动校验 JSON 且不覆盖同名）、下载及移入回收站。
   - **媒体资产闭环**：统一浏览 `output/`、`input/` 与 7 天保留回收站；支持纯 Python 解析 PNG `prompt/workflow` 与 MP4 分辨率/时长、批量打包流式 ZIP 下载、上传参考图、Output 一键复制到 Input、还原与永久清理。
4. **性能监控**
   - **多时间维度与 4 级留存**：`3 分钟`（内存 2s 实时） / `1 小时` · `6 小时` · `24 小时`（SQLite `15s` 聚合，保留 48 小时） / `7 天` · `30 天`（SQLite `5m` 归档，保留 30 天）。
   - **全量监控面板**：4 张瓶颈与余量摘要卡（GPU 热力/频率/限频、显存真实余量与带宽、内存/Swap/CPU、NVMe/网卡吞吐）、GPU 计算进程显存分布、CPU 核心负载、区间模式切换色带、4 组 12 张 SVG 趋势图（支持 `PEAK` 峰值包络与阈值参考线）、CSV/JSON 导出，以及跨重启留存的 Strata 推理 / ComfyUI 生成 / 硬件告警历史表。
5. **日志中心**
   - 在线查看 `strata-qwen4` / `strata-engine` / `comfyui` / `kernel` / `ai-console` 日志，支持行数选择、关键词过滤、自动刷新、高亮错误/OOM 与 `.txt` 导出。
6. **模型与磁盘**
   - 自动扫描 Strata 模型权重/配置引用状态、Strata 引擎目录及 ComfyUI 各模型子目录空间占用分布。

---

## 目录结构

```text
ai-console/
├── app.py                   # FastAPI 入口、路由、SSE 增量推送、安全中间件、后台采样/空闲守护
├── config.py                # 环境变量与 .env 自动加载（路径/端口/设备/阈值/安全）
├── controller.py            # systemd 互斥调度、显存释放等待、启动失败早停、重启支持
├── telemetry.py             # 硬件/进程/服务遥测采集、Mock 仿真、日志与资产盘点
├── storage.py               # SQLite（WAL）多级留存（15s/5m）、AI 任务/事件记录与配置存储
├── assets.py                # ComfyUI 工作流与媒体管理、PNG/MP4 元数据、回收站与流式 ZIP
├── strata_client.py         # Strata 控制面后端代理（白名单校验）
├── comfy_ws.py              # ComfyUI WebSocket 断线重连监听
├── playground.py            # OpenAI 兼容接口流式测速
├── presets.py               # presets.json 解析与校验
├── presets.json             # 默认服务与预设卡片配置
├── mock_state.py            # Mock 模式共享状态
├── requirements.txt         # 运行时依赖
├── requirements-dev.txt     # 开发/测试依赖（pytest）
├── .env.example             # 环境变量配置模板
├── docs/
│   └── CONFIGURATION.md     # 完整配置与多环境适配指南
├── static/                  # 原生前端（index.html / styles.css / app.js）
├── data/
│   └── mock-comfy/          # AI_CONSOLE_MOCK=1 使用的轻量示例资产与工作流
├── tests/                   # pytest 自动化测试套件（Mock + tmp_path）
└── deploy/
    ├── ai-console.service   # 控制台 systemd 单元模板
    ├── strata-qwen4.service # Strata systemd 单元参考模板
    ├── strata-glimmer.service # Strata Glimmer 单元参考模板
    ├── strata-nemochonk.service # Strata NemoChonk 单元参考模板
    ├── comfyui.service      # ComfyUI 单元参考模板
    ├── sudoers.example      # 最小权限免密 systemctl 规则示例
    └── sync-to-server.sh    # 远程同步与重启脚本
```

---

## 快速开始

### 方式一：本地 Mock 预览与开发（无需 GPU）

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt

AI_CONSOLE_MOCK=1 uvicorn app:app --host 127.0.0.1 --port 9100
```

浏览器打开 `http://127.0.0.1:9100/` 即可体验全部 6 个页面，所有开关、图表、工作流编辑与媒体回收站均可交互。

运行自动化测试：

```bash
pytest -q
```

### 方式二：Linux GPU 服务器部署

1. 克隆代码并安装依赖：
   ```bash
   git clone <你的仓库地址> ai-console
   cd ai-console
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
2. 复制并按本机路径修改配置（完整说明见 [docs/CONFIGURATION.md](docs/CONFIGURATION.md)）：
   ```bash
   cp .env.example .env
   # 按需编辑 .env 中的模型路径、ComfyUI 目录、端口、systemd 单元名、网卡/磁盘或访问口令
   ```
3. 手动启动验证：
   ```bash
   .venv/bin/uvicorn app:app --host 0.0.0.0 --port 9000 --workers 1 --timeout-graceful-shutdown 2
   ```
4. 配置 `systemd` 与 `sudoers` 免密切换（可选，生产推荐）：
   - 参考 [deploy/ai-console.service](deploy/ai-console.service) 修改 `User`、路径后放入 `/etc/systemd/system/ai-console.service`。
   - 参考 [deploy/sudoers.example](deploy/sudoers.example) 为控制台运行用户授权受管单元的 `systemctl start/stop/restart`。

详细适配指南（硬件设备指定、自定义端口与反向代理、自定义 `presets.json`、单服务适配、安全与排错）请参阅 **[完整配置与适配指南 (`docs/CONFIGURATION.md`)](docs/CONFIGURATION.md)**。

`deploy/sync-to-server.sh` 是**已有安装的增量更新脚本**。它会先检查远端项目目录、虚拟环境、依赖文件和 systemd 服务单元；全新服务器请先完成上述手动部署步骤，再使用该脚本更新代码。

---

## 核心 API 速览

| 分类 | 方法 | 路径 | 说明 |
|---|---|---|---|
| 遥测 | GET | `/api/overview` | 当前系统/GPU/进程/服务/端口全量快照 |
| 实时流 | GET | `/api/events` | SSE：`init`（全量+历史）与增量 `tick`（2s 周期） |
| 历史 | GET | `/api/history?range=3m\|1h\|6h\|24h\|7d\|30d` | 3m 内存实时，1h~24h `15s` 表，7d~30d `5m` 表，附区间汇总 |
| 任务记录 | GET | `/api/monitor/workloads?range=...&limit=100` | Strata 推理、ComfyUI 任务、模式/告警事件及 DB 留存状态 |
| 导出 | GET | `/api/history/export?range=...&format=csv\|json` | 导出指定时间范围遥测数据 |
| 调度 | POST / GET | `/api/mode` / `/api/presets` | 切换模型模式/预设，支持 `qwen4`/`glimmer`/`nemochonk`/`comfyui`/`stop`/`restart` 与 `preset_id` |
| Strata | GET / POST | `/api/strata/config` `/settings` `/vram` | 参数调优（白名单）、采样默认值与热卸载/加载 |
| ComfyUI | GET / POST | `/api/comfyui/jobs` `/interrupt` `/queue/clear` | 任务列表、节点 WS 进度、中断与清空队列 |
| 工作流 | GET / POST | `/api/workflows` `/file` `/upload` `/save` `/rename` `/delete` | ComfyUI JSON 工作流全生命周期管理 |
| 媒体 | GET / POST | `/api/assets` `/upload` `/to-input` `/metadata` `/delete` `/trash/*` `/zip` | 输入/输出媒体管理、元数据提取、7 天回收站与流式 ZIP |
| 运维 | GET / POST | `/api/logs` `/api/inventory` `/api/playground/chat` `/api/automation/idle` | 日志查询、磁盘模型盘点、测试台与空闲自动停机 |
| 安全 | GET / POST | `/api/auth/status` `/login` `/logout` `/settings` `/api/health` | 口令登录、手动开关与健康检查 |

---

## 安全机制说明

- **访问口令（`AI_CONSOLE_TOKEN`）**：默认留空适配可信局域网免密；设置后除 `/api/health`、`/api/auth/*` 与静态页外，全部 `/api/*`（含 SSE）校验 `Bearer` 头或 HMAC-SHA256 签名 `HttpOnly` Cookie。也可在顶栏“口令”按钮中手动开关，设置会持久化到 SQLite，关闭时保留口令供以后重新开启。
- **只读模式（`AI_CONSOLE_READONLY=1`）**：屏蔽所有状态修改类写接口，仅保留监控查看、下载与无状态测试台。
- **CSRF / 路径越界防护**：校验非 GET `/api/*` 请求的 `Origin`/`Referer` 与 `Host` 同源性；文件、工作流与回收站接口均做 `Path.resolve()` 与目录逃逸校验。

## 许可证

[MIT License](LICENSE)
