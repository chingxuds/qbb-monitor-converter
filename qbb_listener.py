#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
亲宝宝 TF 卡常驻监听脚本 (不依赖 launchd)

替代 launchd StartOnMount 的方案: 主动轮询 /Volumes 检测相机卡。
适用于 launchd 用户域异常(如 bootstrap/load 报 EIO)无法加载 plist 的场景。

用法:
  后台常驻启动:   ./start_listener.sh
  或手动:         nohup python3 qbb_listener.py >> listener.out.log 2>&1 &

行为:
  - 每 POLL_INTERVAL 秒扫描 /Volumes, 找含 DCIM/CHAN0 的亲宝宝相机卡
  - 发现"本次插入尚未处理"的卡 -> 调用 run_card_flow 完整处理
        (拷贝卡到本地 tmp -> 弹卡并 Bark 通知可拔出 -> 离线转码 -> 统一上传 NAS)
  - 卡被弹出(卷消失) -> 清除处理状态, 下次插入重新处理
  - 单进程循环天然无并发; 额外用文件锁防止多个监听实例重复处理
"""
import os
import sys
import time
import logging

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import qbb_platform as plat
import qbb_pipeline as qbb
import qbb_watcher as watcher  # 复用 find_camera_card

POLL_INTERVAL = 15  # 轮询间隔(秒)
LOCK_FILE = os.path.join(HERE, ".qbb_listener.lock")

# 确保子进程能找到系统工具 (nohup / 任务计划程序启动时 PATH 可能较精简)
os.environ["PATH"] = (os.environ.get("PATH", "") + plat.extra_path())

qbb.setup_logging("listener")
log = qbb.log


def acquire_lock():
    """获取单实例文件锁, 失败返回 None。"""
    return plat.acquire_listener_lock(LOCK_FILE)


def main():
    lock = acquire_lock()
    if lock is None:
        log.warning("已有监听实例在运行, 退出")
        sys.exit(1)
    try:
        log.info("监听脚本启动, 轮询 %s 检测亲宝宝TF卡 (间隔 %ss)",
                 "盘符" if plat.IS_WINDOWS else "/Volumes", POLL_INTERVAL)
        qbb.set_bark_context(error="")
        qbb.bark_notify("监听已启动", qbb.bark_body(
            "亲宝宝卡监听已启动",
            [f"轮询间隔：{qbb.P(str(POLL_INTERVAL) + 's')}",
             "插入TF卡后将自动执行 拷贝→弹卡→转码→上传"]), event="listener_started")

        processed = set()  # 本次插入周期内已处理的卷(卡未拔出前不重复处理)
        while True:
            try:
                card = watcher.find_camera_card()
                if card:
                    if card in processed:
                        pass  # 同一次插入已处理, 跳过(等待拔出)
                    else:
                        log.info("检测到未处理TF卡: %s, 开始处理", card)
                        camera_label = qbb.resolve_camera_label(card)
                        # 检测通知统一由 qbb_pipeline.run_card_flow 在抢到执行锁后发出一次,
                        # 避免常驻 listener 与 launchd watcher 双入口各发一条造成重复 Bark。
                        try:
                            qbb.run_card_flow(
                                card,
                                camera_label=camera_label,
                                nas_subdir=qbb.NAS_TARGET_SUBDIR,
                                eject=qbb.EJECT_AFTER_COPY,
                            )
                        except Exception as e:  # noqa: BLE001
                            log.error("插卡流程异常: %s", e)
                            qbb.set_bark_context(error=str(e))
                            qbb.bark_notify("处理失败", qbb.bark_body(
                                "插卡处理流程异常", [f"错误：{e}"]), event="failed")
                        processed.add(card)
                else:
                    if processed:
                        log.info("相机卡已拔出, 清除处理状态, 等待下次插入")
                        processed.clear()
            except Exception as e:  # noqa: BLE001
                log.error("监听循环异常: %s", e)
            time.sleep(POLL_INTERVAL)
    finally:
        plat.release_listener_lock(lock, LOCK_FILE)


if __name__ == "__main__":
    main()
