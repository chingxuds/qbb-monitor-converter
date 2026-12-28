#!/bin/bash
# 将 QBBListener.app 注册为 macOS 登录项(登录/开机自启)
# 用法: ./install_login_item.sh
# 说明: 需在用户本机 Terminal 执行(WorkBuddy 沙箱无 GUI 会话权限)
set -u
APP="/Users/ching/Documents/Code/qbb-video-convert/QBBListener.app"

if [ ! -d "$APP" ]; then
  echo "错误: 找不到 $APP"
  exit 1
fi

echo "正在将 QBBListener.app 添加为登录项 (隐藏运行)..."
osascript -e "tell application \"System Events\" to make login item at end with properties {path:\"$APP\", hidden:true}" \
  && echo "✅ 已添加登录项" \
  || { echo "❌ 添加失败(可能无 GUI 权限, 请在系统设置手动添加)"; exit 1; }

echo ""
echo "当前登录项列表:"
osascript -e 'tell application "System Events" to get the name of every login item'
