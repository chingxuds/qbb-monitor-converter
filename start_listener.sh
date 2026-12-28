#!/bin/bash
# 启动亲宝宝卡监听(后台常驻, 不依赖 launchd)
# 用法: ./start_listener.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
PY_BIN="/Users/ching/.workbuddy/binaries/python/versions/3.13.12/bin/python3"
LOCK="$HERE/.qbb_listener.lock"
OUT="$HERE/listener.out.log"

# 避免重复启动: 若锁文件中的 pid 仍存活, 直接退出
if [ -f "$LOCK" ]; then
  OLD_PID="$(cat "$LOCK" 2>/dev/null)"
  if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
    echo "监听已在运行 (pid=$OLD_PID), 无需重复启动"
    exit 0
  fi
fi

if [ ! -x "$PY_BIN" ]; then
  echo "错误: python 不存在或无执行权限: $PY_BIN"
  exit 1
fi

echo "启动亲宝宝卡监听..."
# nohup + 后台, 脱离终端常驻(重启后需重跑本脚本)
nohup "$PY_BIN" "$HERE/qbb_listener.py" >> "$OUT" 2>&1 &
NEW_PID=$!
echo "已启动, pid=$NEW_PID"
echo "日志: $OUT"
echo "停止: ./stop_listener.sh  或  kill $NEW_PID"
