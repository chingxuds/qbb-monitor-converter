#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
亲宝宝 TF/SD 卡插入守护进程 (由 launchd StartOnMount 触发)

工作流:
  1. 任意卷挂载时, launchd 调用本脚本
  2. 扫描 /Volumes, 检测含特征目录的亲宝宝摄像头卡
  3. 发现后:
     - 发送 Bark 通知 "检测到TF卡插入"
     - 加文件锁, 避免并发重复处理
     - 调用 qbb_pipeline.run_card_flow() 执行完整离线流程:
         a. 把整张卡拷贝到本地 tmp 工作副本(只读卡一次, 降低损耗)
         b. 拷贝完成后自动弹出 TF 卡, 并 Bark 通知 "可安全拔出"
         c. 离线转换 tmp 中的视频为 mp4, 每完成一天即清理该天 tmp 源(节省磁盘)
         d. 全部转换完成后统一上传 NAS
         e. 流水线发送 "开始处理/开始上传/处理完成" 等通知
  4. 未检测到相机卡则静默退出 (例如 NAS 挂载等不相关卷)

TF 卡尚未插入: 检测标记 CARD_MARKERS 已预设为 ["DCIM/CHAN0"]; 插入后若实际卡结构不同,
仅需微调 config.toml 的 [card].markers。拷贝目标为 config.toml 的 paths.tmp_dir。
"""
import os, sys, logging

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import qbb_platform as plat
import qbb_pipeline as qbb   # 复用流水线 / 日志 / Bark

# ----------------------------- 配置 (来自 config.toml) -----------------------------
import qbb_config
# 亲宝宝卡特征: 卷内包含以下相对路径之一即判定为相机卡
CARD_MARKERS = list(qbb_config.CFG["card"]["markers"])
LOCK_FILE    = qbb_config.CFG["card"]["lock_file"]
# -----------------------------------------------------------------

os.makedirs(qbb.LOGS_DIR, exist_ok=True)
qbb.setup_logging("watcher")
log = qbb.log

# 确保子进程能找到系统工具 (launchd / 任务计划程序环境 PATH 较精简)
os.environ["PATH"] = (os.environ.get("PATH", "") + plat.extra_path())


def find_camera_card():
    """返回第一个含 CARD_MARKERS 的相机卡路径(macOS /Volumes 卷 或 Windows 盘符), 否则 None。"""
    cards = plat.find_camera_cards(CARD_MARKERS)
    return cards[0] if cards else None


def acquire_lock():
    return plat.acquire_listener_lock(LOCK_FILE)


def main():
    card = find_camera_card()
    if not card:
        log.info("未检测到亲宝宝TF卡(无 %s), 退出", CARD_MARKERS)
        return

    log.info("检测到亲宝宝TF卡: %s", card)
    # 解析摄像头身份(依据卡内 .info 的 uuid), 用于全程通知标注
    camera_label = qbb.resolve_camera_label(card)
    # 检测通知统一由 qbb_pipeline.run_card_flow 在抢到执行锁后发出一次,
    # 避免 launchd watcher 与常驻 listener 双入口各发一条造成重复 Bark。

    lock = acquire_lock()
    if lock is None:
        log.warning("已有实例在运行, 跳过本次触发")
        qbb.bark_notify("处理跳过", qbb.bark_body(
            "已有实例运行中，本次跳过",
            ["检测到另一实例正在运行，本次触发已跳过"]))
        return
    try:
        # 执行完整离线流程: 拷贝卡到本地 tmp -> 弹出卡(Bark 通知可拔出)
        # -> 离线转换(按天清理 tmp 源) -> 统一上传 NAS
        qbb.run_card_flow(card, camera_label=camera_label,
                          nas_subdir=qbb.NAS_TARGET_SUBDIR, eject=qbb.EJECT_AFTER_COPY)
    except Exception as e:
        log.error("插卡流程异常: %s", e)
        qbb.bark_notify("处理失败", qbb.bark_body(
            "插卡处理流程异常",
            [f"错误：{e}"]))
    finally:
        plat.release_listener_lock(lock, LOCK_FILE)


if __name__ == "__main__":
    main()
