#!/usr/bin/env bash
# 将 SwiftPM 构建产物打包为 macOS .app (菜单栏应用)
# 用法: bash QBBMonitor/Scripts/package_app.sh [--disable-sandbox]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/dist/QBBMonitor.app"

# 允许透传 swift build 参数(如 --arch x86_64 / --arch arm64 / --disable-sandbox)
# 指定 --arch 时 SwiftPM 产物位于 .build/<triple>/release/, 因此用 --show-bin-path 查询真实路径
if [ $# -gt 0 ]; then
    BIN_DIR="$(swift build --show-bin-path -c release --package-path "$ROOT" "$@")"
else
    BIN_DIR="$(swift build --show-bin-path -c release --package-path "$ROOT")"
fi
BIN="$BIN_DIR/QBBMonitor"

if [ $# -gt 0 ]; then
    swift build -c release --package-path "$ROOT" "$@"
else
    swift build -c release --package-path "$ROOT"
fi

if [ ! -x "$BIN" ]; then
    echo "未找到构建产物: $BIN" >&2
    exit 1
fi

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/QBBMonitor"
cp "$ROOT/Info.plist" "$APP/Contents/Info.plist"
chmod +x "$APP/Contents/MacOS/QBBMonitor"

# ad-hoc 签名: GitHub Actions 无开发者证书时仍可本地运行
if command -v codesign >/dev/null 2>&1; then
    codesign --force --deep --sign - "$APP" || echo "警告: ad-hoc 签名失败" >&2
fi

# 去掉隔离属性, 便于本机直接打开
if command -v xattr >/dev/null 2>&1; then
    xattr -dr com.apple.quarantine "$APP" 2>/dev/null || true
fi

(cd "$ROOT/dist" && rm -f QBBMonitor.zip && zip -qry QBBMonitor.zip QBBMonitor.app)
echo "已生成: $APP"
echo "已生成: $ROOT/dist/QBBMonitor.zip"
