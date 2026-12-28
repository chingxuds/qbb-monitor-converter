#!/bin/bash
# 停止亲宝宝卡监听
# 用法: ./stop_listener.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
LOCK="$HERE/.qbb_listener.lock"

if [ -f "$LOCK" ]; then
  PID="$(cat "$LOCK" 2>/dev/null)"
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    kill "$PID" 2>/dev/null && echo "已发送停止信号 (pid=$PID)"
  fi
fi

# 兜底: 清理任何残留的监听进程
if pkill -f "$HERE/qbb_listener.py" 2>/dev/null; then
  echo "已停止监听进程"
else
  echo "监听未在运行"
fi
