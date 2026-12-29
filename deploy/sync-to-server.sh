#!/usr/bin/env bash
# 将本地代码同步到远程 Linux GPU 服务器并重启 ai-console.service
# 用法示例：
#   REMOTE_HOST=192.168.1.100 REMOTE_USER=alice ./deploy/sync-to-server.sh
# 或在本仓库创建 gitignored 的 .deploy.env.local 写入 REMOTE_HOST / REMOTE_USER / REMOTE_DIR / SSH_KEY
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
for env_file in "$ROOT_DIR/.deploy.env.local" "$ROOT_DIR/deploy/.deploy.env.local"; do
  if [ -f "$env_file" ]; then
    # shellcheck disable=SC1090
    source "$env_file"
  fi
done

REMOTE_HOST="${REMOTE_HOST:-${1:-}}"
REMOTE_USER="${REMOTE_USER:-${USER}}"
REMOTE_DIR="${REMOTE_DIR:-/home/${REMOTE_USER}/ai-console}"
SERVICE_UNIT="${AI_CONSOLE_UNIT:-ai-console.service}"
CONSOLE_PORT="${CONSOLE_PORT:-9000}"

if [ -z "$REMOTE_HOST" ]; then
  echo "用法: REMOTE_HOST=<服务器IP或域名> [REMOTE_USER=ubuntu] [REMOTE_DIR=/home/ubuntu/ai-console] [SSH_KEY=~/.ssh/id_ed25519] $0" >&2
  echo "提示: 也可以将上述变量写入 gitignored 文件 .deploy.env.local 中免参数运行。" >&2
  exit 1
fi

echo "[1/5] 校验本地 Python / JS 语法..."
python3 -m py_compile "$ROOT_DIR"/*.py
if command -v node >/dev/null 2>&1; then
  node --check "$ROOT_DIR/static/app.js"
fi

SSH_OPTS=(-o StrictHostKeyChecking=accept-new)
if [ -n "${SSH_KEY:-}" ]; then
  SSH_OPTS+=(-i "$SSH_KEY")
fi
if [ -n "${KNOWN_HOSTS:-}" ]; then
  SSH_OPTS+=(-o UserKnownHostsFile="$KNOWN_HOSTS" -o StrictHostKeyChecking=yes)
fi

# This script updates an existing installation. Fail early with a useful message
# instead of letting a later pip/systemctl command fail on a fresh server.
echo "[2/5] 校验远端部署环境..."
ssh "${SSH_OPTS[@]}" "${REMOTE_USER}@${REMOTE_HOST}" "set -e; \
  if [ ! -d '${REMOTE_DIR}' ]; then echo '远端项目目录不存在: ${REMOTE_DIR}，请先完成全新部署' >&2; exit 1; fi; \
  if [ ! -x '${REMOTE_DIR}/.venv/bin/python' ]; then echo '远端虚拟环境不存在: ${REMOTE_DIR}/.venv，请先创建并安装依赖' >&2; exit 1; fi; \
  if [ ! -f '${REMOTE_DIR}/requirements.txt' ]; then echo '远端依赖文件不存在: ${REMOTE_DIR}/requirements.txt' >&2; exit 1; fi; \
  if ! systemctl cat '${SERVICE_UNIT}' >/dev/null 2>&1; then echo 'systemd 服务不存在: ${SERVICE_UNIT}，请先安装服务单元' >&2; exit 1; fi"

echo "[3/5] 同步代码至 ${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_DIR} ..."
ssh "${SSH_OPTS[@]}" "${REMOTE_USER}@${REMOTE_HOST}" "mkdir -p '${REMOTE_DIR}/static'"
scp "${SSH_OPTS[@]}" "$ROOT_DIR"/*.py "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_DIR}/"
scp "${SSH_OPTS[@]}" "$ROOT_DIR/presets.json" "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_DIR}/"
scp "${SSH_OPTS[@]}" \
  "$ROOT_DIR/static/index.html" \
  "$ROOT_DIR/static/styles.css" \
  "$ROOT_DIR/static/app.js" \
  "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_DIR}/static/"

echo "[4/5] 同步 requirements.txt 并按需更新远端 .venv ..."
LOCAL_REQ_SHA="$(shasum -a 256 "$ROOT_DIR/requirements.txt" | awk '{print $1}')"
REMOTE_REQ_SHA="$(ssh "${SSH_OPTS[@]}" "${REMOTE_USER}@${REMOTE_HOST}" \
  "sha256sum '${REMOTE_DIR}/requirements.txt' 2>/dev/null | awk '{print \$1}' || true")"
scp "${SSH_OPTS[@]}" "$ROOT_DIR/requirements.txt" "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_DIR}/"
if [ "$LOCAL_REQ_SHA" != "$REMOTE_REQ_SHA" ]; then
  echo "requirements.txt 有变化，正在远端 .venv 更新依赖..."
  ssh "${SSH_OPTS[@]}" "${REMOTE_USER}@${REMOTE_HOST}" \
    "'${REMOTE_DIR}/.venv/bin/pip' install -q -r '${REMOTE_DIR}/requirements.txt'"
else
  echo "requirements.txt 无变化，跳过 pip install。"
fi

echo "[5/5] 重启 ${SERVICE_UNIT} 并检查健康状态..."
if ssh "${SSH_OPTS[@]}" "${REMOTE_USER}@${REMOTE_HOST}" "sudo -n systemctl restart '${SERVICE_UNIT}'"; then
  echo "已免密重启 ${SERVICE_UNIT}。"
else
  echo "需要输入远端 sudo 密码重启 ${SERVICE_UNIT}..."
  ssh -t "${SSH_OPTS[@]}" "${REMOTE_USER}@${REMOTE_HOST}" "sudo systemctl restart '${SERVICE_UNIT}'"
fi

ssh "${SSH_OPTS[@]}" "${REMOTE_USER}@${REMOTE_HOST}" \
  "systemctl is-active '${SERVICE_UNIT}' && curl --retry 8 --retry-connrefused --retry-delay 1 -fsS 'http://127.0.0.1:${CONSOLE_PORT}/api/health'"
echo ""
echo "部署完成: http://${REMOTE_HOST}:${CONSOLE_PORT}/"
