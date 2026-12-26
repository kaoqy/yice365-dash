#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

# 若服务已在运行（例如从侧边终端或后台启动），直接提示并成功退出，避免端口占用报错。
if [ "$#" -eq 0 ] && command -v curl >/dev/null 2>&1; then
  PORT="${YICE_PORT:-8787}"
  HOST="${YICE_HOST:-127.0.0.1}"
  case "$HOST" in
    0.0.0.0|::|'') HOST="127.0.0.1" ;;
  esac
  if curl -fsS --max-time 2 "http://${HOST}:${PORT}/api/health" >/dev/null 2>&1; then
    printf '艺测作业台已在运行（端口 %s）。\n' "$PORT"
    printf '  打开: http://localhost:%s/\n' "$PORT"
    printf '  如需重启，请先在正在运行服务的终端里按 Ctrl+C 停止。\n'
    exit 0
  fi
fi

exec python3 -u server.py "$@"
