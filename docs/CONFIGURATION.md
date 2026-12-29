# 完整配置与多环境适配指南

`ai-console` 默认针对 Linux + NVIDIA GPU + `systemd` 节点开箱自动探测大多数参数，同时支持通过 **项目根目录 `.env`**、**环境变量** 与 **`presets.json`** 灵活适配任意服务器路径、端口、硬件设备和部署方式。

---

## 目录

1. [配置方式与优先级](#1-配置方式与优先级)
2. [全量环境变量参考](#2-全量环境变量参考)
3. [适配你的主机硬件（磁盘 / 网卡 / 温度传感器）](#3-适配你的主机硬件磁盘--网卡--温度传感器)
4. [适配自定义端口与反向代理（Nginx / Caddy）](#4-适配自定义端口与反向代理nginx--caddy)
5. [自定义模式切换卡片（`presets.json`）](#5-自定义模式切换卡片presetsjson)
6. [仅运行部分服务（仅 ComfyUI 或仅 LLM）](#6-仅运行部分服务仅-comfyui-或仅-llm)
7. [生产部署：`systemd` + `sudoers` 免密切换](#7-生产部署systemd--sudoers-免密切换)
8. [性能监控数据留存与清理](#8-性能监控数据留存与清理)
9. [常见问题与排查](#9-常见问题与排查)

---

## 1. 配置方式与优先级

[`config.py`](../config.py) 会在启动时自动加载项目根目录下的 `.env`（无需额外安装 `python-dotenv`），优先级如下：

1. **进程环境变量**（最高，如 systemd `Environment=` 或终端 `export`）
2. **项目根目录 `.env`**（复制 `.env.example` 创建，已在 `.gitignore` 中排除）
3. **代码内建默认值 / 自动探测**（最低）

```bash
cp .env.example .env
# 编辑 .env 后重启服务生效
```

> 注：运行 `pytest` 测试套件时会自动跳过本地 `.env`，避免测试受个人环境配置干扰。

---

## 2. 全量环境变量参考

### 2.1 运行模式与节点主目录

| 变量 | 默认值 | 说明 |
|---|---|---|
| `AI_CONSOLE_MOCK` | `0` | 设为 `1` 时启用完全仿真模式（无需 GPU、`nvidia-smi` 或 `systemd`），用于本地演示或测试 |
| `AI_CONSOLE_HOME` | 当前系统用户主目录 | 若控制台运行用户（如 `root`）与模型存放用户不同，可显式指定，例如 `/home/alice` |

### 2.2 服务地址、端口与 systemd 单元

| 变量 | 默认值 | 说明 |
|---|---|---|
| `STRATA_URL` | `http://127.0.0.1:8080` | 后端访问 Strata 引擎的健康检查、指标、控制与测试台地址（端口也会自动同步给前端） |
| `COMFY_URL` | `http://127.0.0.1:8188` | 后端访问 ComfyUI API 与 `/ws` 的地址（端口也会自动同步给前端） |
| `STRATA_PUBLIC_URL` | 空 | 可选：覆盖前端「打开」按钮和代码片段展示的 Strata 访问 URL（适合域名或反向代理场景） |
| `COMFY_PUBLIC_URL` | 空 | 可选：覆盖前端「打开」按钮展示的 ComfyUI 访问 URL |
| `STRATA_UNIT` | `strata-qwen4.service` | Strata Qwen4 对应的 `systemd` 单元名称 |
| `STRATA_GLIMMER_UNIT` | `strata-glimmer.service` | Strata Glimmer 对应的 `systemd` 单元名称 |
| `STRATA_NEMOCHONK_UNIT` | `strata-nemochonk.service` | Strata NemoChonk 对应的 `systemd` 单元名称 |
| `COMFY_UNIT` | `comfyui.service` | ComfyUI 对应的 `systemd` 单元名称 |
| `AI_CONSOLE_UNIT` | `ai-console.service` | 控制台自身的 `systemd` 单元名称（用于日志中心筛选） |

### 2.3 模型、日志与工作流目录

| 变量 | 默认值 | 说明 |
|---|---|---|
| `STRATA_CONFIG_PATH` | 自动探测 `$HOME/Strata/terminal/*.json` | Strata 启动配置文件路径（用于解析当前已挂载的模型文件清单） |
| `STRATA_LOG_PATH` | 与 `STRATA_CONFIG_PATH` 同名 `.log` | Strata 引擎明细日志路径（日志中心「Strata 推理引擎明细」数据源） |
| `STRATA_MODEL_DIR` | 空（自动根据配置或 `$HOME/Strata-data/models` 探测） | 「模型与磁盘」页扫描 Strata 权重文件的目录 |
| `STRATA_ENGINE_DIR` | 空（自动查找 `~/.local/share/strata/components`） | 「模型与磁盘」页展示引擎 `BUILD.json` 的目录 |
| `COMFY_BASE_DIR` | `$HOME/ComfyUI`（Mock 下为 `data/mock-comfy`） | ComfyUI 根目录，需包含 `models/`、`input/`、`output/`、`user/default/workflows/` |

### 2.4 硬件监控目标与告警阈值

| 变量 | 默认值 | 说明 |
|---|---|---|
| `AI_CONSOLE_DISK_MOUNT` | `/` | 监控容量与触发剩余空间告警的挂载点（若模型存放在独立盘，如 `/data`，请改为此路径） |
| `AI_CONSOLE_DISK_DEVICE` | 空（自动选物理主盘） | 监控吞吐/IOPS/Busy% 的块设备名（对应 `/proc/diskstats` 中的设备名，如 `nvme0n1`、`nvme1n1`、`sda`） |
| `AI_CONSOLE_NET_IFACE` | 空（自动选最高流量物理网卡） | 监控上下行速率的网卡名（如 `eth0`、`eno1`、`enp5s0`、`wlan0`） |
| `HISTORY_MAX` | `90` | 内存实时曲线点数（配合默认 2 秒采样 = 最近 3 分钟） |
| `SAMPLE_INTERVAL_S` | `2.0` | 后台遥测采样周期（秒），建议保持 `1.5` ~ `5.0` |
| `VRAM_FREE_WARN_MIB` | `512` | 显存余量提示阈值（MiB）：Strata 活跃且驱动可用显存低于该值时，仅记录到事件历史与 `ai-console` 日志，不作为界面红色告警或错误提示 |
| `GPU_TEMP_WARN_C` | `78` | GPU 温度告警阈值（°C） |
| `DISK_FREE_WARN_GIB` | `50` | 监控挂载点可用空间告警阈值（GiB） |
| `SWAP_USED_WARN_MIB` | `512` | Swap 已用空间超过该值时告警（MiB） |

### 2.5 存储与安全

| 变量 | 默认值 | 说明 |
|---|---|---|
| `TELEMETRY_DB_PATH` | `<project>/data/telemetry.db` | SQLite（WAL）持久化数据库路径 |
| `AI_CONSOLE_PRESETS_PATH` | `<project>/presets.json` | 模式切换预设卡片配置文件路径 |
| `AI_CONSOLE_TOKEN` | 空 | 初始访问口令；非空时开启鉴权，支持页面弹窗登录（HttpOnly Cookie）及 `Authorization: Bearer <token>`。也可在顶栏“口令”按钮中手动开关，手动设置会覆盖并持久化到 SQLite |
| `AI_CONSOLE_READONLY` | `0` | 设为 `1` 后关闭所有状态写操作（无法切换/重启/删图/上传/修改配置） |

手动口令开关通过 `/api/auth/settings` 读写。开启时必须提供非空口令；关闭时保留已保存口令，重启后仍按最后一次开关状态运行。

---

## 3. 适配你的主机硬件（磁盘 / 网卡 / 温度传感器）

1. **查看你的磁盘设备名与挂载点**
   ```bash
   df -h
   lsblk -d -o NAME,SIZE,MODEL
   ```
   若模型目录挂载在 `/mnt/ssd` 且设备为 `nvme1n1`，在 `.env` 中配置：
   ```env
   AI_CONSOLE_DISK_MOUNT=/mnt/ssd
   AI_CONSOLE_DISK_DEVICE=nvme1n1
   ```
2. **查看你的网卡名**
   ```bash
   ip -br link
   ```
   若希望固定监控有线网卡 `eno1`（忽略 Docker/虚拟网桥），在 `.env` 中配置：
   ```env
   AI_CONSOLE_NET_IFACE=eno1
   ```
3. **CPU / NVMe 温度读取**
   - 后端通过 `psutil.sensors_temperatures()` 直接读取 Linux `/sys/class/hwmon`，已兼容 AMD (`k10temp` / `zenpower`)、Intel (`coretemp`) 与常规 ACPI (`cpu_thermal` / `acpitz`)，以及 `nvme` 温度，**无需安装外部工具**。
   - 若某些虚拟机环境没有暴露 `hwmon`，温度会显示 `--°C`，其余监控不受影响。
4. **GPU 监控依赖**
   - 需要系统已安装 NVIDIA 驱动并可在 `PATH` 中调用 `nvidia-smi`。即使部分老驱动不支持 `clocks_event_reasons.active` 字段，[`telemetry.py`](../telemetry.py) 也会自动降级探测可用字段。

---

## 4. 适配自定义端口与反向代理（Nginx / Caddy）

### 4.1 修改本地监听或后端服务端口

- **修改控制台监听端口**：在启动命令或 `deploy/ai-console.service` 中修改 `--port 9000` 为你想要的端口（如 `--port 9100`）。
- **修改 Strata / ComfyUI 端口**：只需在 `.env` 修改：
  ```env
  STRATA_URL=http://127.0.0.1:8000
  COMFY_URL=http://127.0.0.1:8189
  ```
  控制台前端会自动解析新端口，更新「打开」跳转链接与 API 接入示例代码。

### 4.2 通过 Nginx / Caddy 反代并开启公网 HTTPS

如果通过反向代理暴露控制台：
1. **必须禁用代理缓冲以保证 `/api/events` SSE 实时流不被卡住**（控制台已在响应头返回 `X-Accel-Buffering: no`）：
   - **Nginx 示例**：
     ```nginx
     location / {
         proxy_pass http://127.0.0.1:9000;
         proxy_http_version 1.1;
         proxy_set_header Host $host;
         proxy_set_header X-Forwarded-Proto $scheme;
         proxy_buffering off;
         proxy_cache off;
         proxy_read_timeout 3600s;
     }
     ```
2. **务必启用登录口令**（可通过顶栏“口令”按钮设置），防止公网未授权控制主机服务。
3. **同源 CSRF 校验提醒**：所有 `POST` 请求要求 `Origin`（若浏览器发送）与请求 `Host` 完全一致，请确保反代正确传递 `Host` 请求头（例如 `proxy_set_header Host $http_host;` 携带非标准端口时使用 `$http_host`）。
4. **桌面通知限制**：现代浏览器要求仅在 `HTTPS` 或 `http://localhost` 下授权 `Notification` API，纯 HTTP 局域网 IP 访问时桌面通知可能受浏览器策略限制。

---

## 5. 自定义模式切换卡片（`presets.json`）

[`presets.json`](../presets.json) 决定了「调度总览」页展示的可切换服务卡片。支持单服务多档位或自定义名称：

```json
{
  "version": 1,
  "presets": [
    {
      "id": "comfyui",
      "title": "图像 & 视频生成 (ComfyUI)",
      "desc": "扩散模型工作流服务",
      "service_unit": "comfyui.service",
      "target": "comfyui",
      "port": 8188,
      "health_url": "http://127.0.0.1:8188/api/system_stats",
      "icon": "🎨"
    },
    {
      "id": "qwen4-fast",
      "title": "LLM 高速对话",
      "desc": "开启 MTP 投机解码",
      "service_unit": "strata-qwen4.service",
      "target": "qwen4",
      "port": 8080,
      "health_url": "http://127.0.0.1:8080/health",
      "vram_est_mib": 19456,
      "icon": "⚡",
      "strata_config_overrides": {
        "mtp": true,
        "vram_reserve_mib": 576
      }
    }
  ]
}
```

字段说明：
- `id`：预设唯一标识（不可重复）。
- `target`：`"comfyui"`、`"qwen4"`、`"glimmer"` 或 `"nemochonk"`（决定后端互斥启停逻辑对应的服务单元）。
- `service_unit` / `port` / `health_url` / `vram_est_mib` / `icon`：卡片展示信息与参考端口。
- `strata_config_overrides`（可选）：对任一 Strata 目标（`qwen4` / `glimmer` / `nemochonk`）生效；点击该卡片时控制台会自动对比并在必要时通过 `/api/strata/config` 下发参数后重启应用。

---

## 6. 仅运行部分服务（仅 ComfyUI 或仅 LLM）

- **只用 ComfyUI（未安装 Strata）**：
  - 将 `presets.json` 中只保留 `comfyui` 项（或者留着另一项但不点击）。
  - 系统未启动 Strata 时，「Strata 与接口」页仅提示未运行，不会影响「调度总览」「ComfyUI 工作流与媒体」「性能监控」「日志中心」正常使用。
- **只用 Strata / Ollama / vLLM（或仅作硬件监控）**：
  - 若后台模型服务不是 Strata（例如 vLLM / Ollama，提供 `/health` 或端口检查）：
    - 可将 `.env` 中 `STRATA_UNIT` 改为你的实际服务单元名、`STRATA_URL` 指向对应端口（需确保健康检查 `GET <STRATA_URL>/health` 返回 `200` 及 `{"loaded": true}`，或用于纯查看/日志审计）。
    - 「性能监控」和「日志中心」可脱离模型推理接口独立工作。

---

## 7. 生产部署：`systemd` + `sudoers` 免密切换

由于 Web 页面需要调用 `systemctl start / stop / restart` 来切换 GPU 服务，建议为运行控制台的系统用户配置**最小权限免密 `sudo`**：

1. **配置受管服务与控制器**：
   - 将 [`deploy/ai-console.service`](../deploy/ai-console.service) 中的 `User`、`Group`、路径改为你的实际环境，复制到 `/etc/systemd/system/ai-console.service`。
   - 建议在 `strata` 与 `comfyui` 两个服务的 `.service` 中互加 `Conflicts=`（参见 [`deploy/strata-qwen4.service`](../deploy/strata-qwen4.service)），从 systemd 层面兜底防止显存冲突。
2. **配置 sudoers 白名单**（参考 [`deploy/sudoers.example`](../deploy/sudoers.example)）：
   ```bash
   sudo visudo -f /etc/sudoers.d/ai-console
   ```
   写入（将 `<user>` 与服务名改为你的实际值）：
   ```text
   <user> ALL=(root) NOPASSWD: \
     /usr/bin/systemctl start strata-qwen4.service, \
     /usr/bin/systemctl stop strata-qwen4.service, \
     /usr/bin/systemctl restart strata-qwen4.service, \
     /usr/bin/systemctl start comfyui.service, \
     /usr/bin/systemctl stop comfyui.service, \
     /usr/bin/systemctl restart comfyui.service, \
     /usr/bin/systemctl restart ai-console.service
   ```
3. **启用开机自启**：
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now ai-console.service
   ```
4. **远程同步脚本（可选）**：
   - 若从开发机向远程服务器推送更新，可在本地新建（gitignored 的）`.deploy.env.local`：
     ```env
     REMOTE_HOST=你的服务器IP
     REMOTE_USER=你的用户名
     REMOTE_DIR=/home/你的用户名/ai-console
     SSH_KEY=~/.ssh/id_ed25519
     ```
     之后直接运行 `./deploy/sync-to-server.sh` 即可自动完成语法校验、上传、依赖检查与服务重启。

---

## 8. 性能监控数据留存与清理

[`storage.py`](../storage.py) 使用标准库 `sqlite3`（WAL 模式）实现 4 级留存，无额外数据库进程依赖：

| 层级 | 存储位置 / 表 | 采样粒度 | 保留时长 | 用途 |
|---|---|---|---|---|
| Tier 1 | 内存 `_history` 队列 | 2 秒 | 最近 `HISTORY_MAX` 点（默认 3 分钟） | 实时 SSE 曲线 |
| Tier 2 | `samples_15s` | 15 秒均值 + 峰值 + 最低剩余显存 | **48 小时** | `1h` / `6h` / `24h` 曲线 |
| Tier 3 | `samples_5m` | 5 分钟聚合（自动滚动回填） | **30 天** | `7d` / `30d` 长期趋势 |
| Tier 4 | `inference_runs` / `comfy_runs` / `workload_events` | 按事件/任务 | **30 天** | 跨重启保留推理速度、出图耗时与模式/告警事件 |

如需清空历史监控库并重建（会保留配置或重新初始化空库）：

```bash
sudo systemctl stop ai-console.service
rm -f data/telemetry.db data/telemetry.db-*
sudo systemctl start ai-console.service
```

---

## 9. 常见问题与排查

- **点击切换模式报 `sudo: a password is required`**：尚未按第 7 节配置 `/etc/sudoers.d/ai-console`，或 `systemctl` 路径与 `/usr/bin/systemctl` 不一致（可用 `which systemctl` 确认）。
- **页面右上角绿色呼吸灯变灰 / 无数据刷新**：检查浏览器到 `9000` 端口的 `/api/events` SSE 连接是否被代理缓存或端口阻断。
- **ComfyUI 任务运行中进度条始终停在 0%**：ComfyUI 0.50.0 会把节点级 `progress` 事件单播给提交该任务的 `client_id`；通过 ComfyUI 自带 WebUI 提交的任务只展示任务级运行/排队状态与完成耗时。
- **Strata 调优提示无法连接**：仅当 Strata 处于运行态时才暴露 `:8080/config` 控制接口；若处于 ComfyUI 模式或已停机，需先在「调度总览」启动 Strata。
