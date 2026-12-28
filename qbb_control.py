#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
亲宝宝视频处理 - 一键控制脚本
================================
把"插卡自动守护进程"与"立即处理上传"打包成一个可一键启停的服务。

用法 (在脚本所在目录执行):
  python3 qbb_control.py start     # 启动: 加载守护进程(插卡自动触发) + 立即跑一次处理并上传
  python3 qbb_control.py stop      # 停止: 结束正在运行的手动处理进程 + 卸载守护进程
  python3 qbb_control.py restart   # 重启: 先 stop, 再 start
  python3 qbb_control.py status    # 查看当前运行状态

说明:
  - 日志写入 <脚本目录>/logs/<YYYY>/<YYYY-MM>.log (按年建目录、按月汇总一个文件),
    与流水线本身的日志共用, 启动/停止/运行状态都会记录其中。
  - 手动处理进程以后台方式运行, 其 PID 记录在 <脚本目录>/.qbb_run.pid, 便于 stop 时精准终止。
  - 守护进程(插卡自动触发)由 launchd 管理, plist 路径与标签来自 config.toml 的 [service] 段。
"""
import os
import sys
import time
import signal
import logging
import argparse
import subprocess

import qbb_config
CFG = qbb_config.CFG
log = logging.getLogger("qbb_control")

HERE = os.path.dirname(os.path.abspath(__file__))
PYTHON = sys.executable
PIPELINE = os.path.join(HERE, "qbb_pipeline.py")
LAUNCHD_LABEL = CFG["service"]["launchd_label"]
PLIST_PATH = CFG["service"]["plist_path"]
RUN_MODE = CFG["service"].get("run_mode", "run")
PID_FILE = os.path.join(HERE, ".qbb_run.pid")
UID = os.getuid()


# ----------------------------- 日志 -----------------------------
def init_log():
    path = qbb_config.setup_rotated_logging(log, "control")
    return path


# ----------------------------- PID / 进程管理 -----------------------------
def _read_pid():
    try:
        with open(PID_FILE) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def _is_running(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _stop_manual_run():
    pid = _read_pid()
    if _is_running(pid):
        log.info("终止手动处理进程 PID=%s", pid)
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        for _ in range(30):
            if not _is_running(pid):
                break
            time.sleep(1)
        else:
            log.warning("进程 30s 内未退出, 强制结束")
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    else:
        log.info("无运行中的手动处理进程")
    try:
        os.remove(PID_FILE)
    except OSError:
        pass


def _start_manual_run():
    pid = _read_pid()
    if _is_running(pid):
        log.warning("手动处理进程已在运行 (PID=%s), 跳过重复启动", pid)
        return
    log_path = qbb_config.monthly_log_path()
    logf = open(log_path, "a", encoding="utf-8")
    p = subprocess.Popen([PYTHON, PIPELINE, "--mode", RUN_MODE],
                         stdout=logf, stderr=subprocess.STDOUT)
    with open(PID_FILE, "w") as pf:
        pf.write(str(p.pid))
    log.info("手动处理已启动 PID=%s (日志: %s)", p.pid, log_path)


# ----------------------------- launchd 管理 -----------------------------
def _launchctl(*args):
    r = subprocess.run(["launchctl"] + list(args),
                       capture_output=True, text=True, timeout=30)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def _agent_loaded():
    code, _, _ = _launchctl("list", LAUNCHD_LABEL)
    return code == 0


def _load_agent():
    if _agent_loaded():
        log.info("守护进程已加载, 跳过")
        return 0, "already loaded", ""
    code, out, err = _launchctl("bootstrap", f"gui/{UID}", PLIST_PATH)
    if code != 0:
        # 兼容旧版 macOS (无 bootstrap 子命令)
        code, out, err = _launchctl("load", PLIST_PATH)
    return code, out, err


def _unload_agent():
    if not _agent_loaded():
        log.info("守护进程未加载, 跳过")
        return 0, "not loaded", ""
    code, out, err = _launchctl("bootout", f"gui/{UID}/{LAUNCHD_LABEL}")
    if code != 0:
        code, out, err = _launchctl("unload", PLIST_PATH)
    return code, out, err


# ----------------------------- 子命令 -----------------------------
def cmd_start():
    init_log()
    log.info("===== 启动服务 =====")
    code, out, err = _load_agent()
    if code == 0:
        log.info("守护进程已加载(插卡将自动触发处理): %s", LAUNCHD_LABEL)
    else:
        log.warning("守护进程加载失败(可能需真实登录会话/权限): %s | %s", out, err)
    _start_manual_run()
    log.info("===== 启动完成 =====")


def cmd_stop():
    init_log()
    log.info("===== 停止服务 =====")
    _stop_manual_run()
    code, out, err = _unload_agent()
    if code == 0:
        log.info("守护进程已卸载: %s", LAUNCHD_LABEL)
    else:
        log.warning("守护进程卸载失败(可能未加载): %s | %s", out, err)
    log.info("===== 停止完成 =====")


def cmd_restart():
    init_log()
    log.info("===== 重启服务 =====")
    _stop_manual_run()
    _unload_agent()
    time.sleep(1)
    code, out, err = _load_agent()
    if code == 0:
        log.info("守护进程已加载: %s", LAUNCHD_LABEL)
    else:
        log.warning("守护进程加载失败: %s | %s", out, err)
    _start_manual_run()
    log.info("===== 重启完成 =====")


def cmd_status():
    init_log()
    loaded = _agent_loaded()
    pid = _read_pid()
    running = _is_running(pid)
    log.info("守护进程(%s) 已加载: %s", LAUNCHD_LABEL, loaded)
    log.info("手动处理进程 PID=%s 运行中: %s", pid, running)
    print(f"守护进程 {LAUNCHD_LABEL}: {'已加载' if loaded else '未加载'}")
    print(f"手动处理进程: {'运行中 (PID={pid})' if running else '未运行'}")


def main():
    ap = argparse.ArgumentParser(description="亲宝宝视频处理 一键控制")
    ap.add_argument("action", choices=["start", "stop", "restart", "status"])
    args = ap.parse_args()
    {"start": cmd_start, "stop": cmd_stop, "restart": cmd_restart,
     "status": cmd_status}[args.action]()


if __name__ == "__main__":
    main()
