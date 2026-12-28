#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
配置文件加载器 (config loader)

职责:
  - 读取与本文件同目录的 config.toml
  - 暴露一个嵌套字典 CFG, 供 qbb_pipeline.py / qbb_watcher.py 使用
  - 支持通过环境变量 QBB_CONFIG 指定其它配置文件路径 (便于测试/多环境)

使用方式 (在脚本中):
  import qbb_config
  CFG = qbb_config.CFG
  tmp = CFG["paths"]["tmp_dir"]
  pw  = CFG["nas"]["password"]

注意: 依赖 Python 3.11+ 标准库 tomllib。当前运行环境 (python3 3.13) 已满足。
"""
import os
import json
import datetime
import logging
import tomllib

# 默认配置文件: 与本加载器同目录下的 config.toml
# 可用环境变量 QBB_CONFIG 覆盖 (例如指向测试配置)
_DEFAULT_CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.toml")
CONFIG_PATH = os.environ.get("QBB_CONFIG", _DEFAULT_CONFIG)
# macOS 菜单栏 App (QBBMonitor) 写入的配置。存在时对 config.toml 做字段级覆盖,
# 使 App 主界面修改的 SD 卡标识 / 工作目录 / NAS 目录 / Bark 链接 立即对管线生效,
# 无需改动 config.toml, 也不影响未在 App 中配置的其余项。
import qbb_platform as _platform
APP_CONFIG_PATH = os.environ.get("QBB_APP_CONFIG", _platform.app_config_path())


def load_app_config(path=None):
    """读取菜单栏 App 的 JSON 配置; 不存在或解析失败返回 {}。"""
    p = path or APP_CONFIG_PATH
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _set_if(cfg, section, key, value):
    """仅当 value 非空时覆盖 cfg[section][key]。"""
    if value is None or value == "" or value == []:
        return
    if section not in cfg or not isinstance(cfg[section], dict):
        cfg[section] = {}
    cfg[section][key] = value


def apply_app_config(cfg, app_cfg=None):
    """把 App 配置中的字段覆盖到 TOML 配置字典(原地修改并返回)。"""
    if app_cfg is None:
        app_cfg = load_app_config()
    if not app_cfg:
        return cfg
    _set_if(cfg, "paths", "work_dir", app_cfg.get("workDir"))
    _set_if(cfg, "paths", "dst_root", app_cfg.get("dstRoot"))
    _set_if(cfg, "paths", "tmp_dir", app_cfg.get("tmpDir"))
    _set_if(cfg, "paths", "logs_dir", app_cfg.get("logsDir"))
    _set_if(cfg, "nas", "mount", app_cfg.get("nasMount"))
    _set_if(cfg, "nas", "share", app_cfg.get("nasShare"))
    _set_if(cfg, "nas", "target_subdir", app_cfg.get("nasTargetSubdir"))
    _set_if(cfg, "nas", "hosts", app_cfg.get("nasHosts"))
    _set_if(cfg, "bark", "base", app_cfg.get("barkBase"))
    _set_if(cfg, "bark", "keys", app_cfg.get("barkKeys"))
    _set_if(cfg, "bark", "group", app_cfg.get("barkGroup"))
    _set_if(cfg, "card", "markers", app_cfg.get("cardMarkers"))
    _set_if(cfg, "upload", "compare", app_cfg.get("uploadCompare"))
    # 兼容单值 cardMarker (App 主界面输入的 SD 卡标识)
    marker = app_cfg.get("cardMarker")
    if marker and not app_cfg.get("cardMarkers"):
        cfg.setdefault("card", {})["markers"] = [marker]
    return cfg


def _expand_env_paths(cfg):
    """展开路径字段中的 ~ 与 %VAR% (Windows 配置模板需要 %USERPROFILE%)。"""
    for section in ("paths", "nas", "card", "codec"):
        sec = cfg.get(section)
        if not isinstance(sec, dict):
            continue
        for key, val in list(sec.items()):
            if isinstance(val, str) and ("%" in val or val.startswith("~")):
                sec[key] = os.path.expandvars(os.path.expanduser(val))
    return cfg


def load_config(path=None):
    """读取 TOML 配置文件并返回嵌套字典(叠加 App 配置覆盖)。找不到或解析失败会抛出清晰错误。"""
    p = path or CONFIG_PATH
    if not os.path.isfile(p):
        raise FileNotFoundError(
            f"未找到配置文件: {p}\n"
            f"请将 config.toml 放在与 qbb_config.py 同目录, "
            f"或用环境变量 QBB_CONFIG 指定其路径。"
        )
    with open(p, "rb") as f:
        cfg = tomllib.load(f)
    return apply_app_config(_expand_env_paths(cfg))


CFG = load_config()


def monthly_log_path():
    """返回按月归档的日志文件路径: <logs_dir>/<YYYY>/<YYYY-MM>.log。"""
    base = CFG["paths"]["logs_dir"]
    now = datetime.datetime.now()
    return os.path.join(base, f"{now.year}", f"{now.year}-{now.month:02d}.log")


def setup_rotated_logging(logger, run_tag="run"):
    """为给定 logger 挂载: 控制台 handler + 按 年/月 归档的文件 handler。

    日志路径: <logs_dir>/<YYYY>/<YYYY-MM>.log  (每年一个子目录, 每月一个文件,
    不按每次运行拆分; 流水线运行时与控制脚本运行都写入同一文件)。
    重复调用同一 logger 不会重复挂载 handler。
    返回日志文件路径。
    """
    log_path = monthly_log_path()
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    os.makedirs(CFG["paths"]["logs_dir"], exist_ok=True)

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    # 控制台 handler (避免与已存在的 StreamHandler 重复)
    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
               for h in logger.handlers):
        ch = logging.StreamHandler()
        ch.setFormatter(fmt)
        logger.addHandler(ch)

    # 文件 handler (按 年/月; 避免与同一路径的 FileHandler 重复)
    abs_path = os.path.abspath(log_path)
    if not any(isinstance(h, logging.FileHandler) and getattr(h, "baseFilename", "") == abs_path
               for h in logger.handlers):
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)

    logger.setLevel(logging.INFO)
    logger.propagate = False
    return log_path
