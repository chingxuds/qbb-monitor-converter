#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
macOS 菜单栏 App (QBBMonitor) / Windows WPF 托盘壳 与 Python 流水线的桥接层。

所有筛选与分页逻辑下沉到此处, 两端 UI 只负责渲染, 避免长期维护两份边界逻辑
(UInt64 下溢、hasMore 方向、跨午夜时段、Warnning 拼写变体等)。

子命令:
  status          输出 JSON 状态(监听进程/流程锁/日志目录/通知历史条数)
  variables       输出 Bark 通知模板可用内置变量及示例值(JSON)
  events          输出通知事件名与中文标签(JSON)
  test-notify     发送一条测试通知(会记录到通知历史), 用于验证模板与 Bark 链路
  export-config   把当前生效配置导出为 App 的 config.json 结构(供首次导入)
  import-config   把 App 的 config.json 写入生效配置路径(--file 或 stdin)
  listener-start  启动常驻监听(后台进程, 不阻塞)
  listener-stop   停止常驻监听(按锁文件 PID)
  history         通知历史分页筛选(日期/时间/关键词/offset/limit)
  log-files       列出可查看的日志文件(按修改时间倒序)
  logs            日志分页筛选(日期/时间/级别/文本/offset/limit, 倒序最新在前)

App 直接读写 qbb_config.APP_CONFIG_PATH (macOS: ~/Library/Application Support/QBBMonitor/config.json;
Windows: %APPDATA%\\QBBMonitor\\config.json), qbb_config.py 在每次加载时自动叠加该文件
覆盖 config.toml。
"""
import os
import re
import sys
import json
import signal
import argparse
import datetime
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import qbb_config
import qbb_platform as plat
import qbb_pipeline as qbb

LISTENER_LOCK_FILE = os.path.join(HERE, ".qbb_listener.lock")
ROOT_EXTRA_LOGS = ["listener.out.log", "listener.err.log", "watcher.out.log",
                   "watcher.err.log", "listener.launchd.out.log",
                   "listener.launchd.err.log"]

TEMPLATE_VARIABLES = {
    "title": "默认标题",
    "body": "默认正文",
    "timestamp": "发送时间 YYYY-MM-DD HH:MM:SS",
    "event": "通知事件名",
    "camera": "摄像头标识",
    "card_path": "TF 卡挂载路径",
    "copy_files": "本次从 SD 卡拷贝的 .media 文件数",
    "copy_sessions": "本次拷贝的会话数",
    "copy_span_days": "录像跨度天数",
    "copy_start": "最早录像时间 YYYY-MM-DD HH:MM:SS",
    "copy_end": "最晚录像时间 YYYY-MM-DD HH:MM:SS",
    "copy_elapsed": "拷贝耗时(XX天XX小时XX分钟XX秒)",
    "tmp_dir": "本地临时工作副本目录",
    "convert_sessions": "待转换会话数",
    "converted": "本次转码输出 mp4 数",
    "convert_elapsed": "转换耗时",
    "output_dir": "本地转码输出目录",
    "src_dir": "转码源目录",
    "nas_total": "本地成品 mp4 总数",
    "uploaded": "实际上传/覆盖数",
    "duplicate_upload": "重复上传数(与实际传输同值)",
    "nas_skipped": "与 NAS 一致无需重传数",
    "upload_elapsed": "上传耗时",
    "flow_elapsed": "全流程耗时",
    "nas_target": "NAS 目标目录",
    "compare": "上传比对方式",
    "error": "错误信息(无错误为空)",
}

EVENT_LABELS = {
    "listener_started": "监听已启动",
    "card_detected": "检测到 TF 卡",
    "copy_done": "拷贝完成",
    "convert_start": "开始转码",
    "upload_start": "开始上传",
    "local_cleaned": "已清理本地副本",
    "completed": "处理完成",
    "failed": "处理失败",
}

# ---- 日志级别识别 (与 LogStore.swift 完全一致) ----
LOG_LEVELS = ["Info", "Warn", "Error", "Debug", "None"]
_LEVEL_ALIASES = {
    "Info": {"info", "infos", "information", "informational", "notice"},
    "Warn": {"warn", "warns", "warning", "warnings", "warnning", "warnnings",
             "waring", "wraning", "warnig"},
    "Error": {"error", "errors", "err", "eror", "fatal", "critical", "crit", "exception"},
    "Debug": {"debug", "debugs", "dbg", "debugging", "trace", "verbose"},
}
_ALIAS_TO_LEVEL = {a: lvl for lvl, aliases in _LEVEL_ALIASES.items() for a in aliases}
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}[,\.\d]*\s*")
_BRACKET_RE = re.compile(r"\[([^\]]*)\]")
_WORD_RE = re.compile(r"[A-Za-z]+")


def _match_level(token):
    return _ALIAS_TO_LEVEL.get(token.lower())


def log_level_of(line):
    """从日志行识别级别, 无任何层级标记时返回 'None'。"""
    for m in _BRACKET_RE.finditer(line):
        lvl = _match_level(m.group(1).strip())
        if lvl:
            return lvl
    body = _TS_RE.sub("", line, count=1)
    first = None
    for m in _WORD_RE.finditer(body):
        tok = m.group(0)
        if first is None:
            first = tok
        lvl = _match_level(tok)
        if lvl:
            return lvl
    return "None"


def time_window_contains(hm, from_time=None, to_time=None):
    """独立 HH:mm 时段匹配(含首尾); from > to 视为跨午夜时段。"""
    if not from_time and not to_time:
        return True
    if len(hm) != 5:
        return False
    if from_time and to_time and from_time > to_time:
        return hm >= from_time or hm <= to_time
    if from_time and hm < from_time:
        return False
    if to_time and hm > to_time:
        return False
    return True


def _line_date(line):
    s = line[:10]
    if len(s) == 10 and s[4] == "-" and s[7] == "-" and s[:4].isdigit() and s[5:7].isdigit() and s[8:10].isdigit():
        return s
    return None


def _line_time(line):
    s = line[:16]
    if (len(s) == 16 and s[4] == "-" and s[7] == "-" and s[10] == " " and s[13] == ":" and
            all(ch.isdigit() for ch in (s[:4], s[5:7], s[8:10], s[11:13], s[14:16]))):
        return s[11:16]
    return None


def _pid_from_lock(path):
    try:
        with open(path, "r", encoding="ascii") as f:
            pid = int(f.read().strip())
        return pid if plat.process_alive(pid) else 0
    except (OSError, ValueError):
        return 0


def cmd_status():
    listener_pid = _pid_from_lock(LISTENER_LOCK_FILE)
    flow_pid = _pid_from_lock(os.path.join(qbb.WORK_DIR, ".qbb_flow.lock"))
    hist = qbb.bark_history_path()
    count = 0
    if os.path.isfile(hist):
        with open(hist, "r", encoding="utf-8") as f:
            count = sum(1 for _ in f)
    out = {
        "platform": "win" if plat.IS_WINDOWS else "mac",
        "listenerRunning": listener_pid > 0,
        "listenerPid": listener_pid,
        "flowRunning": flow_pid > 0,
        "flowPid": flow_pid,
        "appConfigPath": qbb_config.APP_CONFIG_PATH,
        "appConfigExists": os.path.isfile(qbb_config.APP_CONFIG_PATH),
        "logsDir": qbb.LOGS_DIR,
        "notifyHistoryPath": hist,
        "notifyHistoryCount": count,
        "projectRoot": HERE,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))


def cmd_variables():
    print(json.dumps(TEMPLATE_VARIABLES, ensure_ascii=False, indent=2))


def cmd_events():
    print(json.dumps(EVENT_LABELS, ensure_ascii=False, indent=2))


def cmd_test_notify():
    qbb.set_bark_context(
        camera="QBBMonitor 测试",
        copy_files=123,
        copy_sessions=3,
        copy_span_days=2,
        copy_start="2026-12-26 20:00:00",
        copy_end="2026-12-27 18:10:56",
        copy_elapsed="30分钟12秒",
        converted=3,
        convert_elapsed="56分钟17秒",
        nas_total=3,
        uploaded=0,
        duplicate_upload=0,
        nas_skipped=3,
        upload_elapsed="25分钟",
        flow_elapsed="1小时51分钟29秒",
        output_dir=qbb.DST_ROOT,
        nas_target=os.path.join(qbb.NAS_MOUNT, qbb.NAS_TARGET_SUBDIR),
        compare=qbb.UPLOAD_COMPARE,
        error="",
    )
    ok = qbb.bark_notify("QBBMonitor 测试通知", "这是一条来自菜单栏 App 的测试通知，用于验证 Bark 链路与模板渲染。",
                         event="listener_started")
    print(json.dumps({"sent": ok, "history": qbb.bark_history_path()}, ensure_ascii=False))


def cmd_export_config():
    cfg = qbb_config.CFG
    out = {
        "projectRoot": HERE,
        "cardMarker": (cfg.get("card", {}).get("markers") or ["DCIM/CHAN0"])[0],
        "workDir": cfg["paths"]["work_dir"],
        "logsDir": cfg["paths"]["logs_dir"],
        "dstRoot": cfg["paths"]["dst_root"],
        "tmpDir": cfg["paths"]["tmp_dir"],
        "nasMount": cfg["nas"]["mount"],
        "nasShare": cfg["nas"]["share"],
        "nasTargetSubdir": cfg["nas"]["target_subdir"],
        "nasHosts": list(cfg["nas"].get("hosts", [])),
        "barkBase": cfg["bark"]["base"],
        "barkKeys": list(cfg["bark"]["keys"]),
        "barkGroup": cfg["bark"]["group"],
        "uploadCompare": cfg["upload"]["compare"],
        "templatesEnabled": True,
        "notificationTemplates": {},
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))


def cmd_import_config(args):
    if args.file:
        with open(args.file, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = json.load(sys.stdin)
    if not isinstance(data, dict):
        raise ValueError("配置必须为 JSON 对象")
    path = qbb_config.APP_CONFIG_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(json.dumps({"ok": True, "path": path, "keys": sorted(data.keys())}, ensure_ascii=False))


def cmd_listener_start():
    pid = _pid_from_lock(LISTENER_LOCK_FILE)
    if pid:
        print(json.dumps({"started": False, "alreadyRunning": True, "pid": pid}, ensure_ascii=False))
        return
    script = os.path.join(HERE, "qbb_listener.py")
    logf = open(os.path.join(HERE, "listener.out.log"), "a", encoding="utf-8")
    kwargs = {"stdout": logf, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL,
              "cwd": HERE, "env": os.environ.copy()}
    if plat.IS_WINDOWS:
        kwargs["creationflags"] = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) |
                                   getattr(subprocess, "DETACHED_PROCESS", 0))
    else:
        kwargs["start_new_session"] = True
    p = subprocess.Popen([sys.executable, script], **kwargs)
    logf.close()
    print(json.dumps({"started": True, "pid": p.pid}, ensure_ascii=False))


def cmd_listener_stop():
    pid = _pid_from_lock(LISTENER_LOCK_FILE)
    if not pid:
        print(json.dumps({"stopped": False, "running": False, "pid": 0}, ensure_ascii=False))
        return
    if plat.IS_WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, text=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        os.kill(pid, signal.SIGTERM)
    print(json.dumps({"stopped": True, "pid": pid}, ensure_ascii=False))


# ----------------------------- 通知历史 (分页 + 筛选) -----------------------------
def load_history_page(logs_dir=None, offset=0, limit=50, query="",
                      from_date=None, to_date=None, from_time=None, to_time=None):
    """读取 notify_history.jsonl, 最新在前; 语义与 HistoryStore.loadPage 一致。"""
    path = os.path.join(logs_dir or qbb.LOGS_DIR, "notify_history.jsonl")
    if not os.path.isfile(path):
        return {"items": [], "total": 0}
    with open(path, "r", encoding="utf-8") as f:
        raw_items = []
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                raw_items.append(rec)
    items = []
    for seq, rec in enumerate(raw_items):
        rec = dict(rec)
        rec.setdefault("time", "")
        rec.setdefault("event", "default")
        rec.setdefault("title", "")
        rec.setdefault("body", "")
        rec.setdefault("sent", False)
        rec["seq"] = seq
        rec["id"] = f"{seq}_{rec['time']}_{rec['event']}"
        items.append(rec)
    items.reverse()   # 最新在前
    q = (query or "").strip().lower()
    def _match(rec):
        day = rec["time"][:10]
        if from_date and day < from_date:
            return False
        if to_date and day > to_date:
            return False
        if from_time or to_time:
            hm = rec["time"][11:16]
            if not time_window_contains(hm, from_time, to_time):
                return False
        if q:
            return any(q in str(rec.get(k, "")).lower()
                       for k in ("title", "body", "event", "time"))
        return True
    items = [r for r in items if _match(r)]
    total = len(items)
    start = max(0, min(offset, total))
    end = min(start + max(1, limit), total)
    return {"items": items[start:end], "total": total}


def cmd_history(args):
    print(json.dumps(load_history_page(
        offset=args.offset, limit=args.limit, query=args.query,
        from_date=args.from_date, to_date=args.to_date,
        from_time=args.from_time, to_time=args.to_time), ensure_ascii=False))


# ----------------------------- 日志文件列表与分页读取 -----------------------------
def list_log_files():
    result = []
    logs_dir = qbb.LOGS_DIR
    if os.path.isdir(logs_dir):
        for name in os.listdir(logs_dir):
            p = os.path.join(logs_dir, name)
            if name.endswith(".log") and os.path.isfile(p):
                result.append(p)
            elif os.path.isdir(p):
                try:
                    for child in os.listdir(p):
                        cp = os.path.join(p, child)
                        if child.endswith(".log") and os.path.isfile(cp):
                            result.append(cp)
                except OSError:
                    pass
    for name in ROOT_EXTRA_LOGS:
        p = os.path.join(HERE, name)
        if os.path.isfile(p):
            result.append(p)
    out = []
    for p in result:
        try:
            st = os.stat(p)
        except OSError:
            continue
        label = os.path.basename(p)
        parent = os.path.basename(os.path.dirname(p))
        if re.match(r"^\d{4}$", parent):
            label = f"{parent}/{label}"
        out.append({"path": p, "name": label, "size": st.st_size,
                    "mtime": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")})
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out


def cmd_log_files():
    print(json.dumps(list_log_files(), ensure_ascii=False, indent=2))


def read_log_page(path, offset=0, limit=150, from_date=None, to_date=None,
                  from_time=None, to_time=None, levels=None, query=""):
    """从文件尾按 64KB 块向前分页读取, 不整文件加载; 最新在前。
    语义与 LogStore.readPage 一致。"""
    if not path or not os.path.isfile(path):
        return {"lines": [], "hasMore": False, "path": path or ""}
    size = os.path.getsize(path)
    if size <= 0:
        return {"lines": [], "hasMore": False, "path": path}
    active = set(levels) if levels else set(LOG_LEVELS)
    q = (query or "").strip().lower()
    use_time = bool(from_time or to_time)
    target = max(0, offset) + max(1, limit) + 1
    chunk = 65536
    matched = []
    exhausted = False

    def _classify(line):
        if not line.strip():
            return "skip"
        if log_level_of(line) not in active:
            return "skip"
        day = _line_date(line)
        if day is None:
            # 无日期时间戳的行: 仅在未启用日期/时间筛选时保留
            return "skip" if (from_date or to_date or use_time) else ("keep" if not q or q in line.lower() else "skip")
        if from_date and day < from_date:
            return "before_from"
        if to_date and day > to_date:
            return "skip"
        if use_time and not time_window_contains(_line_time(line) or "", from_time, to_time):
            return "skip"
        if q and q not in line.lower():
            return "skip"
        return "keep"

    with open(path, "rb") as f:
        end = size
        pending = b""
        while end > 0 and len(matched) < target and not exhausted:
            start = max(0, end - chunk)
            f.seek(start)
            part = f.read(end - start)
            end = start
            pending = part + pending
            while True:
                idx = pending.rfind(b"\n")
                if idx < 0:
                    break
                line = pending[idx + 1:].rstrip(b"\r").decode("utf-8", "replace")
                pending = pending[:idx]
                act = _classify(line)
                if act == "keep":
                    matched.append(line)
                elif act == "before_from":
                    exhausted = True
                    break
                if exhausted or len(matched) >= target:
                    break
            if end == 0:
                if pending:
                    line = pending.rstrip(b"\r").decode("utf-8", "replace")
                    if _classify(line) == "keep":
                        matched.append(line)
                exhausted = True

    has_more = (not exhausted) or len(matched) > offset + limit
    start_i = max(0, min(offset, len(matched)))
    return {"lines": matched[start_i:start_i + max(1, limit)], "hasMore": has_more, "path": path}


def cmd_logs(args):
    if args.list:
        print(json.dumps(list_log_files(), ensure_ascii=False, indent=2))
        return
    path = args.path
    if not path and args.name:
        for item in list_log_files():
            if item["name"] == args.name:
                path = item["path"]
                break
    if not path:
        files = list_log_files()
        path = files[0]["path"] if files else ""
    levels = None
    if args.levels:
        levels = [x.strip() for x in args.levels.split(",") if x.strip()]
    print(json.dumps(read_log_page(
        path, offset=args.offset, limit=args.limit,
        from_date=args.from_date, to_date=args.to_date,
        from_time=args.from_time, to_time=args.to_time,
        levels=levels, query=args.query), ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="command", required=True)

    sub.add_parser("status")
    sub.add_parser("variables")
    sub.add_parser("events")
    sub.add_parser("test-notify")
    sub.add_parser("export-config")
    p_imp = sub.add_parser("import-config")
    p_imp.add_argument("--file", help="配置文件路径; 不传则从 stdin 读取")
    sub.add_parser("listener-start")
    sub.add_parser("listener-stop")

    p_hist = sub.add_parser("history")
    p_hist.add_argument("--offset", type=int, default=0)
    p_hist.add_argument("--limit", type=int, default=50)
    p_hist.add_argument("--query", default="")
    p_hist.add_argument("--from-date", default=None)
    p_hist.add_argument("--to-date", default=None)
    p_hist.add_argument("--from-time", default=None)
    p_hist.add_argument("--to-time", default=None)

    p_logs = sub.add_parser("logs")
    p_logs.add_argument("--list", action="store_true")
    p_logs.add_argument("--path", default=None)
    p_logs.add_argument("--name", default=None)
    p_logs.add_argument("--offset", type=int, default=0)
    p_logs.add_argument("--limit", type=int, default=150)
    p_logs.add_argument("--query", default="")
    p_logs.add_argument("--from-date", default=None)
    p_logs.add_argument("--to-date", default=None)
    p_logs.add_argument("--from-time", default=None)
    p_logs.add_argument("--to-time", default=None)
    p_logs.add_argument("--levels", default=None,
                        help="逗号分隔的级别: Info,Warn,Error,Debug,None; 默认全部")
    sub.add_parser("log-files")

    args = ap.parse_args()
    handlers = {
        "status": lambda: cmd_status(),
        "variables": lambda: cmd_variables(),
        "events": lambda: cmd_events(),
        "test-notify": lambda: cmd_test_notify(),
        "export-config": lambda: cmd_export_config(),
        "import-config": lambda: cmd_import_config(args),
        "listener-start": lambda: cmd_listener_start(),
        "listener-stop": lambda: cmd_listener_stop(),
        "history": lambda: cmd_history(args),
        "log-files": lambda: cmd_log_files(),
        "logs": lambda: cmd_logs(args),
    }
    handlers[args.command]()


if __name__ == "__main__":
    main()
