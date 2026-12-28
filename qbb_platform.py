#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
跨平台适配层 (macOS / Windows)

设计目标:
  - qbb_pipeline.py / qbb_listener.py / qbb_watcher.py / qbb_app_bridge.py 只调用本模块,
    不再直接 import fcntl / 调用 diskutil / mount_smbfs / /bin/rm / rsync。
  - macOS 分支保持与历史实现逐字等价 (rsync + diskutil + mount_smbfs + flock)。
  - Windows 分支使用纯 Python + ctypes 实现:
      盘符枚举 + DeviceIoControl 真弹卡 + net use 映射 SMB + shutil.copy2 增量拷贝
      + msvcrt.locking 命名流程锁 + 长路径支持, 不依赖 rsync/cwRsync/Git Bash。
  - macOS 菜单栏 App 与 Windows WPF 托盘壳共用同一份 Python 核心。

可测试性: 设置环境变量 QBB_PLATFORM=win / mac 可强制切换实现 (便于在 macOS 上
验证 Windows 分支逻辑), 未设置时按 sys.platform 自动选择。
"""
import os
import sys

IS_WINDOWS = (os.environ.get("QBB_PLATFORM", "").lower() == "win" or
              (not os.environ.get("QBB_PLATFORM") and sys.platform == "win32"))
IS_MACOS = not IS_WINDOWS

if IS_WINDOWS:
    import qbb_platform_win as _impl
else:
    import qbb_platform_mac as _impl

# 把具体实现暴露出来, 便于测试与排障
impl = _impl

app_config_path = _impl.app_config_path
extra_path = _impl.extra_path
find_camera_cards = _impl.find_camera_cards
eject_volume = _impl.eject_volume
is_mounted = _impl.is_mounted
try_mount = _impl.try_mount
list_shares = _impl.list_shares
copy_tree = _impl.copy_tree
copy_selected = _impl.copy_selected
upload_tree = _impl.upload_tree
remove_tree = _impl.remove_tree
flow_lock = _impl.flow_lock
acquire_listener_lock = _impl.acquire_listener_lock
release_listener_lock = _impl.release_listener_lock
raise_nofile_limit = _impl.raise_nofile_limit
process_alive = _impl.process_alive
