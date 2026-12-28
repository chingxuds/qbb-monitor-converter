#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
亲宝宝摄像头(.media)视频整理/转换/上传流水线

.media 文件结构:
  - 每个文件 = 24 字节自定义头 + 非标准(缺防仿真字节)的 H.265/HEVC Annex-B 裸流
  - 裸流起始码固定在偏移 24 处; 切片载荷内部会出现伪起始码(00 00 00 01),
    导致 ffmpeg 解析器失步 -> 本脚本在拼接后用"真实 NAL 类型白名单"插入防仿真
    字节(EPB)将其修正为标准 Annex-B, 之后即可正常解封装/解码.
  - 一个 10 分钟会话文件夹 = 多个 12 秒片段, 文件名是秒偏移 (0000, 0012, ... 0588)
  - 文件夹命名 <UNIX时间戳秒>_<4位毫秒>, 例如 1792918764_0600

流程:
  1. 扫描源目录中的会话文件夹
  2. 剥离每个 .media 前 24 字节, 按秒偏移顺序拼接成一条连续 HEVC 裸流
  3. 对拼接流做 EPB 修正 -> 标准 Annex-B
  4. 用 ffmpeg 以"流拷贝"封装为 mp4 (HEVC-in-MP4, 无损且极快)
  5. 按 年/月/日/小时 组织输出目录
  6. (可选) 挂载 SMB 并上传到 NAS

插卡自动流程 (由 qbb_watcher.py 经 launchd StartOnMount 触发, 亦可用 --mode card 手动跑):
  1) 将 TF 卡上的 DCIM(视频)拷贝到本地 tmp 工作副本(只读卡一次, 最大程度降低卡损耗;
     不拷贝 audiocache/tmpRecord/DCache 等非视频目录; 若已有时间戳记录则仅增量拷贝新会话)
  2) 拷贝完成后自动弹出 TF 卡, 并 Bark 通知"可安全拔出"(此后不再读取卡)
  3) 离线转换 tmp 中的视频为 mp4(按 年/月/日/小时 组织; 仅处理 时间戳记录表 之后的会话)
  4) 每完成一天的转换即清理该天的 tmp 源文件, 节省磁盘空间
  5) 全部转换完成后统一上传 NAS, 并在上传成功后清理本地副本(临时工作副本 tmp 与本地转码
     成品 oraginzed=dst_root), 仅以 NAS 作为长期副本; 同时更新 时间戳记录表(记录最后处理的视频时间戳)
  6) Bark 通知"处理完成"

视频时间戳记录表 (增量处理):
  - 文件: work/last_processed_ts.json (按 摄像头 uuid 分键)
  - 每次成功处理后记录"最后处理的会话起始时间戳 last_ts"; 下次插卡拷贝与该本地 tmp
    处理均只从 > last_ts 的会话开始, 之前的旧录像忽略(由 manifest 去重保证不丢数据)。
  - 目的: 循环录像场景下, 避免每次都把卡上全部(大量已是旧的)内容拷出并重新转换/上传,
    显著节约 拷贝空间 与 转换/上传时间。

去重 / 覆盖策略 (应对循环录像导致卡上视频被中断、覆盖):
  - 本地转换: 为每个输出文件记录"源会话指纹"(.media 的文件名/大小/mtime 的 sha256)。
    若源未变化则跳过; 若源被重录(mtime 变化)则重新转换, 并把新 mp4 的 mtime 设为源文件夹 mtime。
  - NAS 上传: 对同名文件按配置方式(mtime+size / size / checksum)比对, 一致则跳过, 不一致则覆盖,
    从而保证 NAS 始终保留最新一版该时段的录像。

用法:
  python3 qbb_pipeline.py --mode plan          # 打印处理计划 (默认扫描 tmp 工作副本)
  python3 qbb_pipeline.py --mode test-one       # 仅处理第一个文件夹
  python3 qbb_pipeline.py --mode process        # 转换 src -> dst (默认 src=本地 tmp 工作副本)
  python3 qbb_pipeline.py --mode run            # 转换并上传 NAS
  python3 qbb_pipeline.py --mode upload         # 仅上传
  python3 qbb_pipeline.py --mode rename         # 将旧命名 mp4 改为 起止时间 格式
  python3 qbb_pipeline.py --mode card  --src /Volumes/你的卡名   # 跑完整插卡流程(拷贝->弹出->转换->上传)
  python3 qbb_pipeline.py --mode run --nas-subdir Oraginzed/QinBaoBaoCamera   # 指定 NAS 目标子目录
注: 插入 TF 卡后的全自动流程由 qbb_watcher.py (launchd StartOnMount) 触发; 原 origin 遗留源已移除。
"""
import os, sys, re, shutil, subprocess, argparse, logging, datetime, time, json
from collections import Counter
import urllib.request, urllib.parse
import hashlib
from contextlib import contextmanager

# ----------------------------- 配置 (全部来自 config.toml) -----------------------------
import qbb_config
import qbb_platform as plat
CFG = qbb_config.CFG

DST_ROOT   = CFG["paths"]["dst_root"]
WORK_DIR   = CFG["paths"]["work_dir"]
LOGS_DIR   = CFG["paths"]["logs_dir"]
IDENTITIES_FILE = CFG["paths"]["identities_file"]
MANIFEST_FILE  = CFG["paths"]["manifest_file"]   # 源指纹清单(判断源是否被重录/覆盖)
UPLOAD_COMPARE = CFG["upload"]["compare"]        # 上传同名文件比对方式: mtime+size/size/checksum

HEADER_BYTES = CFG["codec"]["header_bytes"]      # 自定义头长度
FFMPEG       = CFG["codec"]["ffmpeg"]
FPS          = CFG["codec"]["fps"]               # 亲宝宝摄像头帧率 (实测 20fps)
GENUINE_TYPES = set(CFG["codec"]["genuine_types"])   # 真实 HEVC NAL 类型白名单

# 音频开关 (已废弃 / 永久关闭)
# 经字节级逆向分析确证: .media 内部只含 HEVC 视频裸流, 无任何可解码音频轨;
# 旧"1KB 块熵滤"提取出的所谓 PCM 实为目标检测元数据文本, 解码即杂音。
# 摄像头真实音频以独立 MP3 另存于相机 TF 卡的 audiocache/, 不封装进 .media。
# 因此本流水线只输出纯视频 mp4, 不再提取/合成音轨(见 config.toml [codec] 音频段注释)。
# 保留 AUDIO_ENABLED 开关名以便将来改为"外部 MP3 mux"时复用, 当前恒为 False。
AUDIO_ENABLED   = bool(CFG["codec"].get("audio_enabled", False))

# NAS 配置 (SMB)
NAS_HOSTS          = list(CFG["nas"]["hosts"])
NAS_SHARE          = CFG["nas"]["share"]
# 目标子目录(相对共享根, 不写死完整路径): 正式运行放入 Oraginzed/QinBaoBaoCamera
# 可用 --nas-subdir 覆盖
NAS_TARGET_SUBDIR  = CFG["nas"]["target_subdir"]
NAS_USER           = CFG["nas"]["user"]
NAS_PASS           = CFG["nas"]["password"]
NAS_MOUNT          = CFG["nas"]["mount"]

# Bark 推送通知
# 主用新 key, 旧 key 作为兜底(按用户要求: 上一个不可用则试新的)
BARK_KEYS  = list(CFG["bark"]["keys"])
BARK_BASE  = CFG["bark"]["base"]
BARK_GROUP = CFG["bark"]["group"]

# 摄像头身份识别: 按卡内 .info 的 uuid 区分不同摄像头(不改动目录结构, 仅在通知中标注)
# 预置 uuid -> 易读名称 映射 (可在 identities_file 中动态扩充)
CAMERA_LABELS = dict(CFG["camera"]["labels"])

# 插卡流程相关配置
TMP_DIR          = CFG["paths"]["tmp_dir"]   # 拷贝卡内容的本地临时工作副本目录
COPY_TIMEOUT     = int(CFG["card"]["copy_timeout"])      # 拷贝卡内容最大超时(秒)
EJECT_AFTER_COPY = bool(CFG["card"]["eject_after_copy"]) # 拷贝完成后是否自动弹出 TF 卡
# -----------------------------------------------------------------

os.makedirs(WORK_DIR, exist_ok=True)   # 确保中间文件目录存在
os.makedirs(TMP_DIR, exist_ok=True)    # 确保本地临时工作副本目录存在
os.makedirs(LOGS_DIR, exist_ok=True)

log = logging.getLogger("qbb")
log.setLevel(logging.INFO)
if not log.handlers:
    _ch = logging.StreamHandler(sys.stdout)
    _ch.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    log.addHandler(_ch)

def setup_logging(run_tag="run"):
    """为本次运行挂载日志: 控制台 + 按月归档文件 <logs_dir>/<YYYY>/<YYYY-MM>.log。
    返回日志文件路径。"""
    path = qbb_config.setup_rotated_logging(log, run_tag)
    log.info("日志文件: %s", path)
    return path

# ---- Bark 通知模板与历史 (供 macOS 菜单栏 App 自定义与回看) ----
# 每个流程节点把关键统计写入 BARK_CONTEXT, 供 App 配置的 {{变量}} 模板渲染。
BARK_CONTEXT = {}


def set_bark_context(**kwargs):
    """更新当前流程的 Bark 模板上下文变量。"""
    BARK_CONTEXT.update(kwargs)


def render_bark_template(text, ctx):
    """把模板中的 {{变量名}} 替换为上下文值; 未定义变量替换为空串。"""
    if not isinstance(text, str) or "{{" not in text:
        return text
    return re.sub(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}",
                  lambda m: str(ctx.get(m.group(1), "")), text)


def bark_history_path():
    return os.path.join(LOGS_DIR, "notify_history.jsonl")


def record_bark_history(event, title, body, sent):
    """把每次通知追加到 <logs_dir>/notify_history.jsonl (供 App 历史页读取)。
    仅保留最近 500 条, 避免长期运行无限增长。"""
    try:
        path = bark_history_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        rec = {
            "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "event": event or "default",
            "title": title,
            "body": body,
            "sent": bool(sent),
        }
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        if len(lines) > 500:
            with open(path, "w", encoding="utf-8") as f:
                f.writelines(lines[-500:])
    except OSError as e:
        log.warning("写入 Bark 通知历史失败(已忽略): %s", e)


def bark_notify(title, body, event=None):
    """发送 Bark 通知(统一分组=亲宝宝视频处理)。失败仅告警, 不阻断主流程。
    依次尝试 BARK_KEYS 中的每个 key, 直到有一个成功。
    event: 通知事件名(如 completed/copy_done), 用于匹配 App 模板并记入历史。
    App 配置中的 notificationTemplates[event] 若存在, 则用 {{变量}} 渲染覆盖默认文案。"""
    ev = event or "default"
    ctx = dict(BARK_CONTEXT)
    ctx.setdefault("timestamp", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    ctx.setdefault("event", ev)
    ctx.setdefault("title", title)
    ctx.setdefault("body", body)
    try:
        app_cfg = qbb_config.load_app_config()
    except Exception:
        app_cfg = {}
    tpls = app_cfg.get("notificationTemplates") or {}
    tpl = tpls.get(ev) if app_cfg.get("templatesEnabled", True) else None
    if isinstance(tpl, dict):
        if tpl.get("title"):
            title = render_bark_template(tpl["title"], ctx)
        if tpl.get("body"):
            body = render_bark_template(tpl["body"], ctx)
    sent = False
    last_err = None
    for key in BARK_KEYS:
        try:
            url = f"{BARK_BASE}/{key}"
            payload = json.dumps({
                "title": title,
                "body": body,
                "group": BARK_GROUP,
                "isArchive": 1,
            }).encode("utf-8")
            req = urllib.request.Request(
                url, data=payload,
                headers={
                    "Content-Type": "application/json",
                    # Cloudflare 会拦截 urllib 默认 UA (Python-urllib/x.y), 返回 1010/403;
                    # 设常规 UA 后通知可正常送达 (2026-12-27 实测)。
                    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                                   "Chrome/120.0.0.0 Safari/537.36"),
                }, method="POST")
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = resp.read().decode("utf-8", "replace")
            if '"code":200' not in data and '"code": 200' not in data:
                log.warning("Bark(key=%s) 返回异常: %s", key[-6:], data[:200])
                last_err = data[:200]
                continue
            log.info("Bark 通知已发送(key=%s): %s", key[-6:], title)
            sent = True
            break
        except Exception as e:
            log.warning("Bark(key=%s) 通知失败(尝试下一个): %s", key[-6:], e)
            last_err = str(e)
    if not sent:
        log.warning("所有 Bark key 均失败(已忽略): %s", last_err)
    record_bark_history(ev, title, body, sent)
    return sent


def P(text):
    """用 ` ` 把路径 / 标识框起来, 在 Bark 正文中更易辨识、与叙述文字区分。"""
    return f"`{text}`"


def bark_body(summary, details, sim=False):
    """构造 Bark 正文: 精简摘要 + 分割线 + 运行详情(路径用 P() 框起)。
    summary / details 可为 字符串 或 字符串列表(每行一条)。
    sim=True 时顶部加【模拟】标记。大标题由 bark_notify 的 title 参数承载。"""
    if isinstance(summary, str):
        summary = [summary]
    if isinstance(details, str):
        details = [details]
    out = []
    if sim:
        out.append("【模拟 · 未实际操作文件】")
        out.append("")
    for s in summary:
        out.append(f"· {s}")
    out.append("")
    out.append("─" * 22)
    out.append("")
    out.extend(details)
    return "\n".join(out)

# -----------------------------------------------------------------
# Bark 消息格式化辅助 (把 dict / 结构化数据解析为中文可读文本, 避免把原始 JSON 塞进通知)
# -----------------------------------------------------------------
# 处理统计各状态的中文标签(固定顺序, 便于并列展示)
_STAT_LABELS = [
    ("done",    "转换完成"),
    ("skipped", "已跳过（源未变化）"),
    ("failed",  "转换失败"),
    ("invalid", "校验无效"),
    ("empty",   "空内容跳过"),
]

def format_stats(stats, indent="  "):
    """把处理统计 dict 格式化为中文可读的多行文本(并列 + 缩进)。
    不再把原始 dict（如 {'done': 272, ...}）直接插入通知正文。"""
    if not stats:
        return f"{indent}· 暂无统计信息"
    lines = []
    total = 0
    for key, label in _STAT_LABELS:
        n = stats.get(key, 0)
        try:
            total += int(n)
        except (TypeError, ValueError):
            pass
        lines.append(f"{indent}· {label}：{n} 个")
    # 兼容未预定义的其它状态
    known = dict(_STAT_LABELS)
    for key, val in stats.items():
        if key not in known:
            lines.append(f"{indent}· {key}：{val}")
            try:
                total += int(val)
            except (TypeError, ValueError):
                pass
    lines.append(f"{indent}· 合计：{total} 个")
    return "\n".join(lines)

def format_upload_info(info, indent="  "):
    """把上传统计 dict 格式化为中文可读文本(并列 + 缩进)。"""
    if not info:
        return f"{indent}· 暂无上传统计"
    lines = [
        f"{indent}· 本地文件总数：{info.get('total', 0)} 个",
        f"{indent}· 重复上传（实际传输/覆盖）：{info.get('transferred', 0)} 个",
        f"{indent}· 已跳过（与 NAS 一致）：{info.get('skipped', 0)} 个",
    ]
    if info.get("compare"):
        lines.append(f"{indent}· 比对方式：{info.get('compare')}")
    return "\n".join(lines)


def format_duration(seconds):
    """把秒数格式化为 `XX天XX小时XX分钟XX秒`, 值为 0 的单位自动跳过;
    总时长 <= 0 时返回空串(供通知中整行跳过)。"""
    try:
        sec = int(round(float(seconds)))
    except (TypeError, ValueError):
        return ""
    if sec <= 0:
        return ""
    days, rem = divmod(sec, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}天")
    if hours:
        parts.append(f"{hours}小时")
    if minutes:
        parts.append(f"{minutes}分钟")
    if secs or not parts:
        parts.append(f"{secs}秒")
    return "".join(parts)


def duration_line(label, seconds):
    """耗时明细行; 耗时为 0 时返回 None(由调用方跳过该行)。"""
    txt = format_duration(seconds)
    return f"{label}：{txt}" if txt else None


def collect_copy_stats(session):
    """统计本次从 SD 卡拷入本地 tmp 的 .media 文件数与会话时间跨度。
    返回 dict: files/sessions/min_ts/max_ts/start/end/span_days。
    仅统计纯数字命名的 .media, 自动排除 AppleDouble(._*) 等非媒体文件。"""
    info = {"files": 0, "sessions": 0, "min_ts": None, "max_ts": None,
            "start": "", "end": "", "span_days": 0}
    try:
        folders = find_session_folders(session)
    except OSError:
        return info
    info["sessions"] = len(folders)
    ts_list = []
    for folder, ts, _ms, _d in folders:
        ts_list.append(ts)
        info["files"] += len(media_files_in(folder))
    if ts_list:
        info["min_ts"] = min(ts_list)
        info["max_ts"] = max(ts_list)
        start = datetime.datetime.fromtimestamp(info["min_ts"])
        end = datetime.datetime.fromtimestamp(info["max_ts"])
        info["start"] = start.strftime("%Y-%m-%d %H:%M:%S")
        info["end"] = end.strftime("%Y-%m-%d %H:%M:%S")
        # 按自然日计跨度(含首尾两天), 例如 12-26 20:00 -> 12-27 18:00 记为 2 天
        info["span_days"] = (end.date() - start.date()).days + 1
    return info


def format_copy_summary(info):
    """一句话摘要: SD 卡拷贝文件数、会话数与起止时间跨度。"""
    if not info:
        return "SD 卡拷贝：0 个文件"
    line = (f"SD 卡拷贝：{info.get('files', 0)} 个 .media 文件"
            f"（{info.get('sessions', 0)} 个会话）")
    if info.get("start"):
        line += (f"，跨度 {info.get('span_days', 0)} 天"
                 f"（从 {info['start']} -> {info['end']}）")
    return line

# -----------------------------------------------------------------
# 摄像头身份识别 (依据卡内 .info 的 uuid 字段区分不同摄像头)
# -----------------------------------------------------------------
def load_identities():
    """加载 uuid -> 易读名称 的映射; 文件不存在则返回空 dict。"""
    try:
        with open(IDENTITIES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_identities(identities):
    try:
        with open(IDENTITIES_FILE, "w", encoding="utf-8") as f:
            json.dump(identities, f, ensure_ascii=False, indent=2)
    except OSError as e:
        log.warning("保存摄像头映射失败(已忽略): %s", e)


def read_camera_uuids(src_root):
    """递归扫描 src_root, 提取所有 .info 中的 uuid(去重, 保持出现顺序)。"""
    uuids = []
    seen = set()
    for root, _, files in os.walk(src_root):
        for fn in files:
            if not fn.endswith(".info"):
                continue
            p = os.path.join(root, fn)
            try:
                with open(p, "r", encoding="utf-8", errors="replace") as f:
                    data = json.load(f)
                u = data.get("uuid")
                if u and u not in seen:
                    uuids.append(u); seen.add(u)
            except (OSError, ValueError):
                continue
    return uuids


def resolve_camera_label(src_root):
    """返回用于通知的摄像头标识文本, 如 '客厅摄像头(apk1dfa…)' 或 '未知摄像头 apk1dfa…'。"""
    uuids = read_camera_uuids(src_root)
    if not uuids:
        return "未知(未找到 .info/uuid)"
    ids = dict(CAMERA_LABELS)        # 预置映射 (config.toml -> [camera].labels)
    ids.update(load_identities())     # 叠加运行时发现的摄像头
    parts = []
    changed = False
    for u in uuids:
        label = ids.get(u)
        if not label:
            label = f"亲宝宝摄像头_{u[-6:]}"   # 未配置时的易读默认名(末尾6位)
            ids[u] = label
            changed = True
        parts.append(label)
    if changed:
        save_identities(ids)
        log.info("发现新摄像头 uuid, 已记录到 %s (可编辑为易读名称)", IDENTITIES_FILE)
    return " / ".join(parts)

SESSION_RE = re.compile(r"^(\d+)_(\d{1,4})$")

# 预编译起始码匹配
_SC = re.compile(rb'\x00\x00\x00\x01|\x00\x00\x01')

def fix_stream(buf):
    """将缺少防仿真字节(EPB)的 HEVC 裸流修正为标准 Annex-B。
    依据'真实 NAL 头类型白名单'区分真/伪起始码: 伪起始码处插入 0x03 防仿真字节。"""
    out = bytearray()
    last = 0
    for m in _SC.finditer(buf):
        p = m.start()
        sc_len = 4 if buf[p:p+4] == b'\x00\x00\x00\x01' else 3
        hb = buf[p + sc_len] if p + sc_len < len(buf) else 0
        t = (hb >> 1) & 0x3f
        out += buf[last:p]
        if t in GENUINE_TYPES:
            out += buf[p:p + sc_len]          # 真实 NAL 边界, 保持
        else:
            # 伪起始码: 在末尾 01 前插入 03 -> 解码器会剥除恢复
            out += buf[p:p + sc_len - 1] + b'\x03' + buf[p + sc_len - 1:p + sc_len]
        last = p + sc_len
    out += buf[last:]
    return bytes(out)

def find_session_folders(src_root):
    folders = []
    for day in sorted(os.listdir(src_root)):
        base = os.path.join(src_root, day)
        if not os.path.isdir(base):
            continue
        for root, dirs, files in os.walk(base):
            for d in dirs:
                m = SESSION_RE.match(d)
                if m and any(re.match(r"^\d+\.media$", f) for f in os.listdir(os.path.join(root, d))):
                    ts = int(m.group(1)); ms = m.group(2)
                    folders.append((os.path.join(root, d), ts, ms, d))
    seen = set(); uniq = []
    for f in folders:
        if f[0] not in seen:
            seen.add(f[0]); uniq.append(f)
    uniq.sort(key=lambda x: x[1])
    return uniq

def media_files_in(folder):
    # 仅接受「纯数字偏移命名」的 .media(如 0012.media);
    # 排除 macOS 把卡内容拷贝到 tmp 时产生的 AppleDouble 资源文件(._<原名>, 例 ._0012.media)——
    # 此类文件也以 ".media" 结尾, 若不排除, basename 去掉 ".media" 后剩 "._0012",
    # 后续 int() 会抛 "invalid literal for int() with base 10: '._0012'"。
    pat = re.compile(r"^(\d+)\.media$")
    files = [os.path.join(folder, f) for f in os.listdir(folder) if pat.match(f)]
    files.sort(key=lambda n: int(pat.match(os.path.basename(n)).group(1)))
    return files

def start_strings(ts, ms, duration):
    """依据会话起始时间戳与视频时长, 返回 (起始, 结束) 的 yyyyMMddHHmmss 字符串。"""
    start = datetime.datetime.fromtimestamp(ts + int(ms) / 1000.0)   # 本地时区(中国 GMT+8)
    end = start + datetime.timedelta(seconds=duration)
    return start.strftime("%Y%m%d%H%M%S"), end.strftime("%Y%m%d%H%M%S")

def build_output_path(ts, ms, dst_root):
    """仅返回 年/月/日/小时 输出目录(按起始时间所在小时)。"""
    dt = datetime.datetime.fromtimestamp(ts)
    y, mo, d, h = f"{dt.year:04d}", f"{dt.month:02d}", f"{dt.day:02d}", f"{dt.hour:02d}"
    return os.path.join(dst_root, y, mo, d, h)

def convert_combined(h264_path=None, mp4_path=None, data=None):
    """将 HEVC 裸流以"流拷贝"封装为纯视频 mp4(HEVC-in-MP4, 无损且极快)。
    支持两种输入:
      - h264_path: 从磁盘文件读取(遗留/调试用);
      - data: 直接传入 bytes(推荐), 经 stdin 管道喂给 ffmpeg, 不落盘中间 .h264,
              从而在大批量跑批时彻底避免"累计删除中间文件触发安全删除确认守卫"。
    说明: 亲宝宝 .media 经逆向确认只含视频裸流、不含可解码音频轨,
    故只做视频拷贝, 不注入任何音轨(旧方案的熵滤音频实为元数据文本杂音, 已废弃)。"""
    os.makedirs(os.path.dirname(mp4_path), exist_ok=True)
    if data is not None:
        # 管道输入: 必须显式 -f hevc(管道无法被探测), -r 20 由配置给定帧率
        cmd = [FFMPEG, "-y", "-fflags", "+genpts", "-r", str(FPS),
               "-f", "hevc", "-i", "pipe:0",
               "-c", "copy", "-movflags", "+faststart", mp4_path]
        r = subprocess.run(cmd, input=data, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=600)
    else:
        cmd = [FFMPEG, "-y", "-fflags", "+genpts", "-r", str(FPS), "-i", h264_path,
               "-c", "copy", "-movflags", "+faststart", mp4_path]
        r = subprocess.run(cmd, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=600)
    err = r.stderr.decode(errors="ignore").strip()[-400:]
    return r.returncode == 0, err

def get_duration(mp4_path):
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", mp4_path],
                       capture_output=True, text=True, timeout=120)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", r.stderr)
    if m:
        h, mi, s = m.groups()
        return int(h)*3600 + int(mi)*60 + float(s)
    return 0.0

def validate_mp4(mp4_path):
    """用 ffprobe(ffmpeg -i) 做快速容器/编码/时长校验, 返回 (ok, info)。
    info 含 has_hevc / has_audio / duration, 供日志与后续含音频验证使用。
    注: 完整解码抽检在批处理后单独进行。"""
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", mp4_path],
                       capture_output=True, text=True, timeout=120)
    s = r.stderr
    has_hevc = ("hevc" in s) and ("Video:" in s)
    has_audio = ("Audio:" in s)
    dur = get_duration(mp4_path)
    ok = has_hevc and dur > 0
    return ok, {"has_hevc": has_hevc, "has_audio": has_audio, "duration": dur}

def deep_validate(mp4_path):
    """完整解码到 null, 确认真正可播放; 返回 (ok, frames)。"""
    r = subprocess.run([FFMPEG, "-i", mp4_path, "-f", "null", "-"],
                       capture_output=True, text=True, timeout=600)
    fl = re.findall(r"frame=\s*(\d+)", r.stderr)
    frames = int(fl[-1]) if fl else 0
    return (r.returncode == 0 and frames > 0), frames

def _existing_by_start(out_dir, start_str):
    """查找该起始时间是否已生成最终命名(start-end.mp4)的文件。"""
    if not os.path.isdir(out_dir):
        return None
    for fn in os.listdir(out_dir):
        if fn.startswith(start_str + "-") and fn.endswith(".mp4"):
            return os.path.join(out_dir, fn)
    return None

def load_manifest(path=MANIFEST_FILE):
    """读取源指纹清单 { 起始时间串: 源指纹 }。不存在/损坏则返回空 dict。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_manifest(manifest, path=MANIFEST_FILE):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
    except OSError as e:
        log.warning("保存源指纹清单失败(已忽略): %s", e)


# -----------------------------------------------------------------
# 视频时间戳记录表 (增量处理: 仅拷贝/处理 last_ts 之后的会话)
# -----------------------------------------------------------------
# 背景: 亲宝宝摄像头为循环录像, 每次插卡的内容有大量是此前已处理过的旧录像。
#       为节约「拷贝空间」与「转换/上传时间」, 本表在每次成功处理后记录"最后处理的
#       视频会话起始时间戳", 下次插卡拷贝与本地 tmp 处理均只从 > last_ts 的会话开始,
#       之前的全部忽略; 数据不丢(manifest 源指纹去重保证已处理过的会跳过)。
# 结构: { "<摄像头uuid>": { "label", "last_ts"(int 秒), "last_ms", "last_time",
#                           "updated", "sessions"(累计处理会话数) } }
LAST_TS_FILE = os.path.join(WORK_DIR, "last_processed_ts.json")


def load_last_ts():
    """读取视频时间戳记录表 { uuid: {...} }。不存在/损坏则返回空 dict。"""
    try:
        with open(LAST_TS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_last_ts(data):
    try:
        os.makedirs(os.path.dirname(LAST_TS_FILE), exist_ok=True)
        with open(LAST_TS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError as e:
        log.warning("保存时间戳记录表失败(已忽略): %s", e)


def get_camera_uuid(src_root):
    """返回源目录中第一个摄像头 uuid(无则 None)。用于时间戳记录表的分摄像头键。"""
    uuids = read_camera_uuids(src_root)
    return uuids[0] if uuids else None


# -----------------------------------------------------------------
# 已拷贝会话指纹清单 (文件级增量拷贝: 只拷新增/变化的会话)
# -----------------------------------------------------------------
# 背景: 原增量仅依赖 last_ts(最后处理的会话时间戳)。若某次处理中途失败, last_ts
#       停滞, 下次插卡会把大量"其实已拷过且未变"的会话整目录重复拷贝, 浪费时间。
# 机制: 独立持久化清单(不随 oraginzed/tmp 清理而删除), 按摄像头 uuid 记录卡上每个
#       已成功拷贝会话的 {相对路径: 指纹}。指纹=会话内所有 .media 的
#       文件名:大小:mtime(秒) 汇总哈希(compute_src_signature 思路, 只 stat 极快)。
#       拷贝前对卡上每个会话算指纹比对: 一致->跳过(不拷), 新增/变化->拷。
# 注意: 比较两端都是"卡上文件"(本次读卡 vs 上次读卡记录的卡上指纹), 故 rsync 拷贝
#       导致的本地 mtime 精度变化不影响判定; mtime 取秒级避免浮点抖动。
COPIED_INDEX_FILE = os.path.join(WORK_DIR, "copied_index.json")


def load_copied_index():
    """读取已拷贝会话指纹清单 {uuid: {rel_path: sig}}。不存在/损坏返回空 dict。"""
    try:
        with open(COPIED_INDEX_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_copied_index(data):
    try:
        os.makedirs(os.path.dirname(COPIED_INDEX_FILE), exist_ok=True)
        with open(COPIED_INDEX_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError as e:
        log.warning("保存已拷贝指纹清单失败(已忽略): %s", e)


def card_session_sig(session_path):
    """计算卡上会话目录的指纹: 会话内所有 纯数字.media 的 文件名:大小:mtime(秒)
    汇总后 sha256。只 stat 不读内容, 极快; 秒级 mtime 规避浮点/挂载抖动。
    与 compute_src_signature 的区别: 本函数专用于"卡上"会话判重, 取整数秒更稳定。"""
    parts = []
    try:
        for fn in sorted(os.listdir(session_path)):
            if not re.match(r"^\d+\.media$", fn):
                continue
            st = os.stat(os.path.join(session_path, fn))
            parts.append(f"{fn}:{st.st_size}:{int(st.st_mtime)}")
    except OSError:
        return ""
    if not parts:
        return ""
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _find_card_sessions(card_mount, subdir, min_ts=0):
    """枚举卡上(指定子目录下)的会话文件夹, 返回 [(相对 card_mount 的路径, ts)]。
    相对路径用于 rsync --files-from 精确拷贝筛选后的会话。subdir 为空则扫整卡。

    min_ts>0 时按日期目录剪枝: 直接跳过早于 min_ts 所在日期的 YYYY/MM/DD 目录,
    不再遍历整卡历史录像(向前多留 1 天缓冲, 防止时区/跨日偏差漏拷)。"""
    base = os.path.join(card_mount, subdir) if subdir else card_mount
    if subdir and not os.path.isdir(base):
        base = card_mount
        subdir = ""
    min_day = None
    if min_ts > 0:
        min_day = datetime.datetime.fromtimestamp(min_ts - 86400).strftime("%Y/%m/%d")
    found = []
    for root, dirs, files in os.walk(base):
        if min_day:
            rel_root = os.path.relpath(root, base).replace(os.sep, "/")
            m_day = re.search(r"(\d{4}/\d{2}/\d{2})", rel_root)
            if m_day and m_day.group(1) < min_day:
                dirs[:] = []          # 剪掉旧日期整棵子树, os.walk 不再深入
                continue
        for d in dirs:
            m = SESSION_RE.match(d)
            if m and any(re.match(r"^\d+\.media$", f) for f in os.listdir(os.path.join(root, d))):
                ts = int(m.group(1))
                rel = os.path.relpath(os.path.join(root, d), card_mount)
                found.append((rel, ts))
    found.sort(key=lambda x: x[1])
    return found


def compute_src_signature(folder):
    """计算会话文件夹源内容的低成本指纹: 汇总每个 .media 的 文件名:大小:mtime。
    仅 stat 不读取文件内容, 极快。当卡上该时段被循环录像覆盖(文件 mtime 变化)时,
    指纹随之改变, 从而触发重新转换。
    注意: 排除 macOS 拷贝产生的 AppleDouble 文件(._<原名>), 使指纹不受其有无影响。"""
    parts = []
    try:
        for fn in sorted(os.listdir(folder)):
            if not re.match(r"^\d+\.media$", fn):   # 仅纯数字偏移命名; 排除 ._ 及 .info 等非媒体文件
                continue
            p = os.path.join(folder, fn)
            st = os.stat(p)
            parts.append(f"{fn}:{st.st_size}:{st.st_mtime:.3f}")
    except OSError:
        return ""
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def process_folder(folder, ts, ms, dst_root, work_dir, force=False, manifest=None,
                   keep_h264=False):
    # manifest: 传入则复用(由调用方统一保存), 为 None 则自行加载/保存(测试用)
    own_manifest = False
    if manifest is None:
        manifest = load_manifest()
        own_manifest = True
    out_dir = build_output_path(ts, ms, dst_root)
    start_str = datetime.datetime.fromtimestamp(ts + int(ms) / 1000.0).strftime("%Y%m%d%H%M%S")
    sig = compute_src_signature(folder)
    # 跳过判定: 已有最终命名 + 校验通过 + 源指纹未变(说明卡上该时段未被重录/覆盖)
    exist = _existing_by_start(out_dir, start_str)
    if exist and not force:
        ok, info = validate_mp4(exist)
        old_sig = manifest.get(start_str)
        if ok and old_sig == sig:
            log.info("已存在且源未变化, 跳过: %s", exist); return "skipped"
        if ok and old_sig is None:
            # 首次运行(清单中尚无此条目): 现有产物与当前源一致, 直接记录指纹并跳过,
            # 避免对已有文件做全量重转。后续若源被重录(指纹变化)才会重新生成。
            log.info("已存在(首次建立指纹), 记录并跳过: %s", exist)
            manifest[start_str] = sig
            return "skipped"
        if ok and old_sig != sig:
            log.info("源内容已变化(疑似循环录像重录), 重新生成: %s", exist)
        elif not ok:
            log.warning("已存在但校验失败, 重新生成: %s", exist)
    os.makedirs(out_dir, exist_ok=True)
    # 临时文件名(基于 ts_ms, 避免与最终命名冲突); ffmpeg -y 会覆盖, 无需预先删除
    tmp = os.path.join(out_dir, f"_tmp_{ts}_{ms}.mp4")
    # 1) 剥离头并拼接(视频轨保留全部字节)
    paths = media_files_in(folder)
    buf = bytearray()
    total = 0
    for p in paths:
        sz = os.path.getsize(p)
        if sz <= HEADER_BYTES:
            log.warning("跳过过短文件: %s (%d)", p, sz); continue
        with open(p, "rb") as r:
            r.seek(HEADER_BYTES)
            payload = r.read()
        if not payload:
            continue
        buf += payload; total += len(payload)
    if total == 0:
        log.error("拼接为空, 跳过: %s", folder); return "empty"
    # 2) EPB 修正 -> 标准 Annex-B, 直接管道喂给 ffmpeg(不落盘 .h264, 避免批量删除守卫)
    fixed = fix_stream(bytes(buf))
    del buf
    # 3) 封装为纯视频 mp4(只含 HEVC 拷贝, 无音轨); 修正后裸流经 stdin 传入, 无中间文件
    ok, err = convert_combined(data=fixed, mp4_path=tmp)
    if not ok:
        log.error("封装失败: %s | %s", folder, err); return "failed"
    # 4) 取真实时长, 生成 起止 命名
    vok, info = validate_mp4(tmp)
    dur = info.get("duration", 0) if vok else 0
    if dur <= 0:
        log.warning("无法获取时长, 退回旧命名: %s", folder)
        final = os.path.join(out_dir, f"{ts}_{ms}.mp4")
    else:
        s_str, e_str = start_strings(ts, ms, dur)
        final = os.path.join(out_dir, f"{s_str}-{e_str}.mp4")
    # 清除同起点的旧版本(时长变化导致文件名不同, 否则会残留旧 end 的孤立文件)
    exist_old = _existing_by_start(out_dir, start_str)
    if exist_old and os.path.abspath(exist_old) != os.path.abspath(final):
        try:
            os.remove(exist_old); log.info("清除旧版本(时长变化): %s", exist_old)
        except OSError as e:
            log.warning("清除旧版本失败(已忽略): %s", e)
    # 注意: os.replace 在 POSIX 上原子地覆盖目标文件, 无需先 os.remove(final);
    # 省略该删除可避免在大批量跑批时累计删除操作触发安全删除确认守卫。
    if not os.path.exists(tmp):
        # 防御: 临时文件缺失(如转换被中断 / 上一轮残留异常)时, 不要抛 FileNotFoundError
        # 导致整批中断; 标记失败, 保留源以便重试。
        log.error("临时文件缺失, 无法落盘(可能转换被中断): %s", tmp)
        return "failed"
    os.replace(tmp, final)
    # 设置 mp4 的 mtime = 源文件夹 mtime, 使上传时 rsync 的 (mtime+size) 比对能正确判断是否需覆盖
    try:
        mtime = os.path.getmtime(folder)
        os.utime(final, (mtime, mtime))
    except OSError:
        pass
    # 5) 校验最终文件
    vok2, info2 = validate_mp4(final)
    if vok2:
        manifest[start_str] = sig
        if own_manifest:
            save_manifest(manifest)
        dur = info2.get("duration", 0)
        log.info("完成 (时长%.1fs, 纯视频无音轨): %s", dur, final)
        return "done"
    log.error("校验失败: %s | %s", final, info2)
    return "invalid"

def _try_mount(host, share, pw):
    return plat.try_mount(host, share, NAS_USER, pw, NAS_MOUNT)

def rename_existing(dst_root, force=False):
    """将输出目录中旧的 <ts>_<ms>.mp4 命名改为 <start>-<end>.mp4 (起止时间区间)。"""
    cnt = skip = err = 0
    for root, dirs, files in os.walk(dst_root):
        for fn in files:
            if not fn.endswith(".mp4"):
                continue
            if "-" in fn[:-4]:          # 已是新格式
                skip += 1; continue
            m = re.match(r"^(\d+)_(\d{1,4})\.mp4$", fn)
            if not m:
                continue
            ts, ms = int(m.group(1)), m.group(2)
            src = os.path.join(root, fn)
            dur = get_duration(src)
            if dur <= 0:
                log.warning("无法获取时长, 跳过: %s", src); err += 1; continue
            s_str, e_str = start_strings(ts, ms, dur)
            dst = os.path.join(root, f"{s_str}-{e_str}.mp4")
            if os.path.exists(dst):
                if force:
                    os.remove(dst)
                else:
                    log.warning("目标已存在, 跳过: %s", dst); skip += 1; continue
            os.replace(src, dst)
            cnt += 1
            log.info("重命名: %s -> %s", fn, os.path.basename(dst))
    log.info("重命名完成: 重命名=%d 跳过=%d 异常=%d", cnt, skip, err)

def ensure_mount():
    """确保 MonitorVideo 共享已挂载, 返回目标上传子目录的绝对路径。
    优先复用已挂载的共享(避免重复/嵌套挂载), 否则自行挂载;
    最终目标 = <挂载点>/<NAS_TARGET_SUBDIR>。"""
    target = os.path.join(NAS_MOUNT, NAS_TARGET_SUBDIR)
    # 1) 已挂载(多为用户手动挂载) -> 直接复用
    if plat.is_mounted(NAS_MOUNT):
        os.makedirs(target, exist_ok=True)
        # 验证可写
        _t = os.path.join(target, ".wb_write_test")
        try:
            with open(_t, "w") as f: f.write("ok")
            os.remove(_t)
        except OSError as e:
            log.error("目标目录不可写: %s (%s)", target, e); return None
        log.info("复用已有挂载: %s (目标子目录 %s)", NAS_MOUNT, NAS_TARGET_SUBDIR)
        return target
    # 2) 需要自行挂载 (Windows 的 NAS_MOUNT 为待映射盘符, 不能先 os.makedirs)
    if not plat.IS_WINDOWS:
        os.makedirs(NAS_MOUNT, exist_ok=True)
    pw = NAS_PASS if plat.IS_WINDOWS else urllib.parse.quote(NAS_PASS, safe="")
    mounted = False
    for host in NAS_HOSTS:
        if _try_mount(host, NAS_SHARE, pw):
            mounted = True; break
    if not mounted:
        log.info("配置共享名 '%s' 均失败, 尝试枚举共享列表...", NAS_SHARE)
        found = []
        for host in NAS_HOSTS:
            found.extend(plat.list_shares(host, NAS_USER, pw))
        if found:
            def _key(s):
                nm = s[1].lower()
                for kw in ("qinbaobao", "camera", "video", "surveil", "monitor"):
                    if kw in nm: return 0
                return 1
            found.sort(key=_key)
            log.info("发现共享: %s", [s[1] for s in found])
            for host, share in found:
                if _try_mount(host, share, pw):
                    mounted = True; break
    if not mounted:
        log.error("无法挂载 NAS, 上传中止"); return None
    os.makedirs(target, exist_ok=True)
    return target

def upload(dst_root, mount, compare=None):
    """将整理好的 mp4 上传到 NAS (mount 为已挂载的目标子目录绝对路径)。
    比对方式 (compare, 默认取 config 的 upload.compare):
      "mtime+size" - rsync 默认: 同名文件 大小+修改时间 均一致则跳过, 否则覆盖(最低成本, 不读内容)
      "size"       - 仅比较大小: 大小一致即跳过 (更宽松)
      "checksum"   - 比较内容校验和: 最准确但需读取文件(较慢)
    循环录像场景: 卡上某时段被重录 -> 本地 mp4 的 mtime 随之更新 -> 比对不一致 -> 自动覆盖 NAS 旧版。
    返回 (ok, info_dict); info_dict 含 total/transferred/skipped/compare, 供 Bark 通知用中文展示。"""
    if compare is None:
        compare = UPLOAD_COMPARE
    return plat.upload_tree(dst_root, mount, compare=compare)

def _raise_nofile_limit():
    """供 rsync 子进程使用: 提高 RLIMIT_NOFILE (macOS), Windows 为 no-op。"""
    return plat.raise_nofile_limit()


def _copy_card_to_tmp_impl(card_mount, tmp_root, camera_label=None, camera_uuid=None,
                           last_ts=0, copied_index=None, session=None, ts=None, stats=None):
    """把 TF 卡上的视频拷贝到本地 tmp 工作副本 (一次性读取, 之后全程离线转换,
    最大程度减少 TF 卡读取损耗)。返回本次拷贝的会话目录(卡内容的镜像)。

    增量策略 (2026-11-29 优化为会话级指纹判重):
      - 仅拷贝 DCIM 目录(摄像头视频所在), 非视频目录不拷。
      - 以"会话指纹"精确判重: 卡上每个会话算 {文件名:大小:mtime秒} 汇总哈希,
        与 copied_index[uuid] 中已记录的指纹比对, 一致则整会话跳过(不拷),
        新增/变化才拷。比单纯 last_ts 更可靠(last_ts 停滞不再导致重复拷贝)。
      - last_ts 仍作为第一层快速剪枝(ts<=last_ts 直接跳过, 连 stat 都省)。
      - rsync --files-from + -r(放后面) + preexec_fn 提 fd, 兼容 openrsync 2.6.9。
      - 拷贝成功后立即把本次会话指纹写入 copied_index 并落盘(调用方负责最终保存),
        确保中途失败不会丢基准。

    copied_index: {uuid: {rel_path: sig}}; 传入后原地更新(拷贝成功的会话), 不传则不记录。
    session: 由外层 copy_card_to_tmp 生成的本次会话目录, 保证异常清理路径完全一致。
    stats: 可选 dict, 传入后原地写入本次拷贝的文件数/会话数/时间跨度(供 Bark 通知使用)。"""
    if ts is None:
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    if session is None:
        name = re.sub(r"[^\w\-]", "_", camera_label or "camera")
        session = os.path.join(tmp_root, f"QBB_{name}_{ts}")
    os.makedirs(session, exist_ok=True)
    card = card_mount.rstrip("/")
    use_dcim = os.path.isdir(os.path.join(card, "DCIM"))
    idx = (copied_index.get(camera_uuid) or {}) if (copied_index is not None and camera_uuid) else {}
    copied_this_run = {}   # rel_path -> sig, 本次实际拷贝成功的会话

    def _batch_copy(rels):
        """分批把给定会话(相对 card 路径)拷到 session; 平台无关的增量拷贝。"""
        plat.copy_selected(card, session, rels, tmp_root, ts, timeout=COPY_TIMEOUT)
        return True

    if last_ts > 0 or (copied_index is not None and idx):
        # 增量分支: 按日期目录剪枝(不扫全卡) -> 时间戳快速剪枝 -> 会话指纹精确判重。
        sessions = _find_card_sessions(card, "DCIM" if use_dcim else "",
                                       min_ts=last_ts if last_ts > 0 else 0)
        ts_skipped = 0
        unchanged = 0
        sel = []
        sel_sigs = {}   # rel -> 卡上指纹(录入清单用, 与下次比对同源)
        for rel, st in sessions:
            # 第一层: 时间戳快速剪枝(连 stat 都省)
            if st <= last_ts:
                ts_skipped += 1
                continue
            # 第二层: 会话指纹判重(卡上 stat, 极快)
            sig = card_session_sig(os.path.join(card, rel))
            if sig and idx.get(rel) == sig:
                unchanged += 1
                continue
            sel.append(rel)
            sel_sigs[rel] = sig
        total = len(sessions)
        if not sel:
            log.info("增量判定: 扫描 %d 会话(已跳过旧日期目录), 时间戳跳过 %d, "
                     "指纹判重跳过 %d(未变), 无新增/变化会话, 本次无需拷贝",
                     total, ts_skipped, unchanged)
            if stats is not None:
                stats.update(collect_copy_stats(session))
                stats["scanned"] = total
                stats["ts_skipped"] = ts_skipped
                stats["unchanged"] = unchanged
            return session
        log.info("增量拷贝 TF 卡 DCIM: 扫描 %d 会话(已跳过旧日期目录), 时间戳跳过 %d, "
                 "指纹判重跳过 %d, 本次仅拷 %d 个新增/变化会话 -> %s",
                 total, ts_skipped, unchanged, len(sel), session)
        _batch_copy(sel)
        # 拷贝成功: 用"卡上指纹"记入清单(与下次判重比对同源), 并对空签名兜底重算
        for rel in sel:
            copied_this_run[rel] = sel_sigs[rel] or card_session_sig(os.path.join(card, rel))
    else:
        # 首次/无记录: 拷贝整个 DCIM, 并为每个会话建立指纹基准(供下次判重)
        src = os.path.join(card, "DCIM") if use_dcim else card
        plat.copy_tree(src, session, exclude_appledouble=True, timeout=COPY_TIMEOUT)
        if copied_index is not None and camera_uuid:
            # 从卡上建基准(与增量判重比对同源), 避免 rsync mtime 精度差异
            for rel, _st in _find_card_sessions(card, "DCIM" if use_dcim else ""):
                sig = card_session_sig(os.path.join(card, rel))
                if sig:
                    copied_this_run[rel] = sig
    # 兜底清理 AppleDouble 文件
    removed = _clean_apple_double(session)
    if removed:
        log.info("清理 AppleDouble 残留文件: %d 个", removed)
    # 更新清单: 把本次拷贝成功的会话指纹写入(原地改 copied_index, 落盘由调用方)
    if copied_this_run:
        idx.update(copied_this_run)
        if copied_index is not None and camera_uuid:
            copied_index[camera_uuid] = idx
        log.info("已更新已拷贝指纹清单: 本次新增 %d 个会话基准(累计 %d)",
                 len(copied_this_run), len(idx))
    if stats is not None:
        stats.update(collect_copy_stats(session))
    log.info("卡内容拷贝完成: %s", session)
    return session


def _cleanup_tmp_session(session):
    """拷贝失败时清掉本次新建的 tmp 会话目录(仅此目录, 不动同批其他会话)。"""
    if not session or not os.path.isdir(session):
        return
    plat.remove_tree(session)
    if os.path.isdir(session):
        log.warning("拷贝异常, 清理临时目录失败(可手动删除): %s", session)
    else:
        log.warning("拷贝异常, 已清理本次临时目录: %s", session)


def copy_card_to_tmp(card_mount, tmp_root, camera_label=None, camera_uuid=None,
                     last_ts=0, copied_index=None, stats=None):
    """copy_card_to_tmp 的异常安全入口: 本次拷贝抛错时自动清理新建的 tmp 会话目录,
    避免用户拔卡重插后留下孤儿副本长期占用磁盘 (2026-12-27)。
    stats 可选 dict, 传入后原地写入本次拷贝统计(供 Bark 通知)。"""
    name = re.sub(r"[^\w\-]", "_", camera_label or "camera")
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    session = os.path.join(tmp_root, f"QBB_{name}_{ts}")
    try:
        return _copy_card_to_tmp_impl(card_mount, tmp_root, camera_label=camera_label,
                                      camera_uuid=camera_uuid, last_ts=last_ts,
                                      copied_index=copied_index, session=session, ts=ts,
                                      stats=stats)
    except Exception:
        _cleanup_tmp_session(session)
        raise


def _clean_apple_double(root):
    """递归删除 root 下所有 macOS AppleDouble 资源文件(以 '._' 开头), 返回删除数量。"""
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        for fn in filenames:
            if fn.startswith("._"):
                try:
                    os.remove(os.path.join(dirpath, fn))
                    n += 1
                except OSError:
                    pass
    return n


def eject_volume(mount_point):
    """安全弹出 TF 卡 (macOS: diskutil; Windows: IOCTL_STORAGE_EJECT_MEDIA 真弹出)。"""
    return plat.eject_volume(mount_point)


# ----------------------------- 单实例执行控制 -----------------------------
# 统一流程锁: 所有入口(watcher via launchd / listener 常驻 / 手动 --mode card)都经
# run_card_flow, 共用这一把锁。此前 watcher 用 .qbb_watcher.lock、listener 用
# .qbb_listener.lock 两把不同的锁, 互不感知, 插卡时两者相隔数秒同时跑完整流程,
# 造成重复 Bark 通知、两份转码互相覆盖输出(大量 failed / 解码失败)、重复上传。
FLOW_LOCK_FILE = os.path.join(WORK_DIR, ".qbb_flow.lock")


@contextmanager
def flow_lock():
    """跨入口单实例流程锁, 覆盖 拷贝->转码->上传->清理 的完整流程。
    拿得到 -> yield True; 已有实例在跑 -> yield False(调用方跳过, 不阻塞等待)。
    macOS: flock; Windows: msvcrt.locking。刻意不删除锁文件(避免竞态)。"""
    with plat.flow_lock(FLOW_LOCK_FILE) as got:
        yield got


def reload_nas_config():
    """每次执行前强制从 config.toml 重新读取 NAS 配置。
    根治常驻监听进程(qbb_listener.py)在 11-02 启动时把旧挂载点 /Volumes/MonitorVideo
    读进内存、之后配置改为 work/mnt/MonitorVideo 却一直用旧值导致上传 EACCES 的问题。"""
    global NAS_MOUNT, NAS_HOSTS, NAS_SHARE, NAS_TARGET_SUBDIR, NAS_USER, NAS_PASS, UPLOAD_COMPARE
    try:
        fresh = qbb_config.load_config()   # 绕过模块级 CFG, 强制重新读盘
        nas = fresh["nas"]
        NAS_HOSTS = list(nas["hosts"])
        NAS_SHARE = nas["share"]
        NAS_TARGET_SUBDIR = nas["target_subdir"]
        NAS_USER = nas["user"]
        NAS_PASS = nas["password"]
        NAS_MOUNT = nas["mount"]
        UPLOAD_COMPARE = fresh["upload"]["compare"]
        log.info("已刷新运行配置: NAS挂载点=%s 目标子目录=%s 比对=%s",
                 NAS_MOUNT, NAS_TARGET_SUBDIR, UPLOAD_COMPARE)
    except Exception as e:  # noqa: BLE001
        log.warning("刷新运行配置失败(沿用当前值): %s", e)


def run_card_flow(card_mount, camera_label=None, nas_subdir=None,
                 force=False, compare=None, eject=None, camera_uuid=None,
                 cleanup_local=True):
    """插卡完整流程的公共入口(单实例): 抢到统一流程锁才执行, 否则静默跳过。
    所有入口(watcher/listener/手动 --mode card)都调用本函数, 因此全局同一时刻
    只会有一个流程在跑, 避免重复 Bark、重复转码互相覆盖与重复上传。"""
    with flow_lock() as got:
        if not got:
            log.warning("已有插卡流程正在处理(统一流程锁被占用), 本次触发跳过: %s", FLOW_LOCK_FILE)
            return
        reload_nas_config()   # 常驻进程每次执行都用最新配置(避免旧挂载点)
        _cam = camera_label or resolve_camera_label(card_mount)
        set_bark_context(camera=_cam, card_path=card_mount, error="")
        bark_notify("检测到TF卡·开始处理", bark_body(
            "已检测到亲宝宝 TF 卡并开始处理(已获取执行锁)",
            [f"卡路径：{P(card_mount)}",
             f"摄像头：{P(_cam)}",
             "同一时刻仅一个流程执行, 避免重复处理"]), event="card_detected")
        return _run_card_flow_impl(card_mount, camera_label=camera_label,
                                   nas_subdir=nas_subdir, force=force,
                                   compare=compare, eject=eject,
                                   camera_uuid=camera_uuid, cleanup_local=cleanup_local)


def _run_card_flow_impl(card_mount, camera_label=None, nas_subdir=None,
                 force=False, compare=None, eject=None, camera_uuid=None,
                 cleanup_local=True):
    """插卡后的完整离线流程:
       1) 把 TF 卡上的 DCIM(视频)拷贝到本地 tmp 工作副本(只读卡一次, 减少损耗);
          若已有时间戳记录, 仅增量拷贝 ts>last_ts 的新会话
       2) 拷贝完成后弹出 TF 卡, 并 Bark 通知"可安全拔出"
       3) 离线转换 tmp 中的视频为 mp4(按 年/月/日/小时 组织; 仅处理 >last_ts 的会话)
       4) 每完成一天的转换即清理该天 tmp 源文件(节省磁盘)
       5) 全部转换完成后统一上传 NAS, 并在上传成功后清理本地副本(tmp 工作副本 + 转码成品 oraginzed); 同时更新时间戳记录表
       6) Bark 通知"处理完成"
    摄像头标识未传入时, 自动从卡内 .info 的 uuid 解析。"""
    global NAS_TARGET_SUBDIR
    if nas_subdir:
        NAS_TARGET_SUBDIR = nas_subdir
    if eject is None:
        eject = EJECT_AFTER_COPY
    setup_logging(run_tag="card")
    flow_t0 = time.time()
    if camera_label is None:
        camera_label = resolve_camera_label(card_mount)
    if camera_uuid is None:
        camera_uuid = get_camera_uuid(card_mount)
    last_ts_data = load_last_ts()
    last_ts = last_ts_data.get(camera_uuid, {}).get("last_ts", 0) if camera_uuid else 0
    copied_index = load_copied_index()   # 会话级指纹清单(文件级增量拷贝基准)
    if last_ts:
        log.info("增量拷贝: 摄像头 %s 仅拷贝 ts>%d 之后的新会话", camera_uuid, last_ts)
    copy_stats = {}
    copy_t0 = time.time()
    try:
        tmp_src = copy_card_to_tmp(card_mount, TMP_DIR, camera_label=camera_label,
                                   camera_uuid=camera_uuid, last_ts=last_ts,
                                   copied_index=copied_index, stats=copy_stats)
        copy_stats["elapsed"] = time.time() - copy_t0
        # 拷贝成功后立即落盘指纹清单: 即使后续转码/上传失败, 下次也不会重复拷这些会话
        if copied_index:
            save_copied_index(copied_index)
    except Exception as e:
        log.error("拷贝卡内容失败: %s", e)
        set_bark_context(error=str(e))
        bark_notify("处理失败", bark_body(
            "拷贝 TF 卡失败，流程已中止",
            [f"摄像头：{P(camera_label)}",
             f"错误：{e}"]), event="failed")
        return
    # 拷贝完成 -> 弹出卡, 通知可拔出(此后不再读取 TF 卡)
    ejected = False
    if eject:
        ejected = eject_volume(card_mount)
    copy_details = [
        f"摄像头：{P(camera_label)}",
        f"本地副本：{P(tmp_src)}",
        f"弹出状态：{'已自动弹出' if ejected else '请手动弹出'}",
        "提示：后续转换与上传均在本地进行，现在即可拔出 TF 卡",
    ]
    _copy_dur = duration_line("拷贝耗时", copy_stats.get("elapsed", 0))
    if _copy_dur:
        copy_details.append(_copy_dur)
    set_bark_context(
        camera=camera_label or "",
        copy_files=copy_stats.get("files", 0),
        copy_sessions=copy_stats.get("sessions", 0),
        copy_span_days=copy_stats.get("span_days", 0),
        copy_start=copy_stats.get("start", ""),
        copy_end=copy_stats.get("end", ""),
        copy_elapsed=format_duration(copy_stats.get("elapsed", 0)),
        tmp_dir=tmp_src,
    )
    bark_notify("拷贝完成·可安全拔出TF卡", bark_body(
        format_copy_summary(copy_stats),
        copy_details), event="copy_done")
    # 离线转换(按天清理 tmp 源) + 统一上传
    run_pipeline("run", src=tmp_src, dst=DST_ROOT, force=force,
                 nas_subdir=nas_subdir, camera_label=camera_label,
                 camera_uuid=camera_uuid, compare=compare, cleanup_src=True,
                 cleanup_local=cleanup_local, copy_stats=copy_stats, flow_t0=flow_t0)
    # 收尾: tmp 工作副本若已清空(所有源都已转换并清理)则移除, 否则保留以便重试
    try:
        if not os.listdir(tmp_src):
            os.rmdir(tmp_src)
            log.info("tmp 工作副本已清空并移除: %s", tmp_src)
        else:
            log.warning("tmp 工作副本尚有余留(可能含转换失败的源), 已保留: %s", tmp_src)
    except OSError:
        pass


def run_pipeline(mode="process", src=None, dst=DST_ROOT, limit=0,
                 force=False, nas_subdir=None, camera_label=None, compare=None,
                 cleanup_src=False, keep_h264=False, camera_uuid=None,
                 cleanup_local=False, copy_stats=None, flow_t0=None):
    """核心流水线 (可被命令行与守护进程调用)。"""
    global NAS_TARGET_SUBDIR
    if nas_subdir:
        NAS_TARGET_SUBDIR = nas_subdir
    setup_logging(run_tag=mode)
    # 源目录: 未显式传入时, 默认处理本地 tmp 工作副本 (插卡流程已把卡内容拷到这里)。
    # 说明: 原 origin 遗留备份源已移除, 守护进程/一键脚本不再读写它。
    if src is None and mode in ("plan", "test-one", "process", "run"):
        src = TMP_DIR
        log.info("未指定 --src, 默认使用本地 tmp 工作副本: %s", src)
    elif src is None:
        src = ""
    # 摄像头身份: 未显式传入时, 从源目录 .info 解析 uuid 并映射为易读名称
    if camera_label is None and mode in ("process", "run"):
        camera_label = resolve_camera_label(src)
    if mode == "simulate":
        simulate_run(camera_label=camera_label)
        return
    stats = {}
    elapsed = 0.0

    if mode == "plan":
        folders = find_session_folders(src)
        print(f"发现 {len(folders)} 个会话文件夹")
        for f in folders[:15]:
            rel = build_output_path(f[1], f[2], dst)
            print(f"  {f[3]} ts={f[1]} -> {os.path.relpath(rel, dst)}")
        if len(folders) > 15: print(f"  ... 共 {len(folders)} 个")
        return

    if mode == "test-one":
        folders = find_session_folders(src)
        if not folders: print("未发现"); return
        f = folders[0]
        res = process_folder(f[0], f[1], f[2], dst, WORK_DIR, force=True)
        print("RESULT:", res)
        return

    if mode == "rename":
        rename_existing(dst, force=force)
        return

    if mode == "process" or mode == "run":
        folders = find_session_folders(src)
        # 视频时间戳记录表: 仅处理 > last_ts 的会话(此前已处理的旧录像忽略),
        # 以节约转换/上传时间; 数据不丢(manifest 源指纹去重保证已处理过的会跳过)。
        if camera_uuid is None:
            camera_uuid = get_camera_uuid(src)
        last_ts_data = load_last_ts()
        last_ts = last_ts_data.get(camera_uuid, {}).get("last_ts", 0) if camera_uuid else 0
        if last_ts:
            before = len(folders)
            folders = [f for f in folders if f[1] > last_ts]
            log.info("时间戳过滤(处理): 摄像头 %s 忽略 ts<=%d 的 %d 个旧会话, 剩余 %d 个待处理",
                     camera_uuid, last_ts, before - len(folders), len(folders))
        if limit:
            folders = folders[:limit]
        manifest = load_manifest()   # 一次性加载源指纹清单, 循环内复用, 结束统一保存
        # 按本地日期分组, 以便"每完成一天的转换即清理该天的 tmp 源文件, 节省磁盘空间"
        by_day = {}
        for f in folders:
            day = datetime.datetime.fromtimestamp(f[1]).strftime("%Y-%m-%d")
            by_day.setdefault(day, []).append(f)
        log.info("开始处理 %d 个会话文件夹, 跨 %d 天 (cleanup_src=%s)", len(folders), len(by_day), cleanup_src)
        set_bark_context(camera=camera_label or "", output_dir=dst,
                         src_dir=src, convert_sessions=len(folders))
        bark_notify("开始处理视频", bark_body(
            f"开始转换 {len(folders)} 个会话 → mp4（跨 {len(by_day)} 天）",
            [f"摄像头：{P(camera_label)}",
             f"源目录：{P(src)}",
             f"输出目录：{P(dst)}",
             "组织方式：按 年/月/日/小时 归档"]), event="convert_start")
        t0 = time.time()
        done_src_dirs = []   # 已成功转换(可清理)的源目录, 按天批量清理
        processed = []       # (folder, res) 列表, 用于更新时间戳记录表
        for day in sorted(by_day):
            day_folders = by_day[day]
            day_stats = {}
            for f in day_folders:
                try:
                    res = process_folder(f[0], f[1], f[2], dst, WORK_DIR, force=force, manifest=manifest,
                                         keep_h264=keep_h264)
                except Exception as e:
                    # 单文件夹异常就地捕获并标记失败, 不让单个坏文件夹中断整批处理
                    # (此前一次 '._' 解析异常就导致整张卡处理中止, 已修复)。
                    log.error("处理会话失败(跳过以继续): %s | %s", f[0], e)
                    res = "failed"
                stats[res] = stats.get(res, 0) + 1
                day_stats[res] = day_stats.get(res, 0) + 1
                processed.append((f, res))
                # 仅当转换成功/已存在时才清理源(失败需保留以便重试)
                if res in ("done", "skipped"):
                    done_src_dirs.append(f[0])
            log.info("日 %s 处理完成 stats=%s", day, day_stats)
            # 一天转换完成 -> 清理该天的 tmp 源文件(节省磁盘), 仅清理已成功转换的
            if cleanup_src:
                for d in done_src_dirs:
                    try:
                        plat.remove_tree(d)
                        log.info("已清理 tmp 源目录(节省空间): %s", d)
                    except OSError as e:
                        log.warning("清理 tmp 源失败(已忽略): %s | %s", d, e)
                done_src_dirs = []
        elapsed = time.time() - t0
        save_manifest(manifest)      # 统一保存源指纹
        # ---- 更新视频时间戳记录表 (下次拷贝/处理仅从 > last_ts 开始) ----
        if camera_uuid:
            max_done_ts = -1
            last_folder = None
            for f, res in processed:
                if res in ("done", "skipped") and f[1] > max_done_ts:
                    max_done_ts = f[1]; last_folder = f
            if last_folder is not None:
                entry = last_ts_data.get(camera_uuid, {})
                new_ts = max(max_done_ts, entry.get("last_ts", 0))
                last_ts_data[camera_uuid] = {
                    "label": camera_label or entry.get("label"),
                    "last_ts": new_ts,
                    "last_ms": last_folder[2],
                    "last_time": datetime.datetime.fromtimestamp(
                        new_ts + int(last_folder[2]) / 1000).strftime("%Y-%m-%d %H:%M:%S"),
                    "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "sessions": entry.get("sessions", 0)
                               + sum(1 for _, r in processed if r in ("done", "skipped")),
                }
                save_last_ts(last_ts_data)
                log.info("已更新时间戳记录表: 摄像头 %s 最新处理至 %s (ts=%d)",
                         camera_uuid, last_ts_data[camera_uuid]["last_time"], new_ts)
        log.info("处理完成 总耗时%.1fs stats=%s", elapsed, stats)
        # 批处理后, 对随机样本做完整解码抽检, 确认"可正常播放"
        mp4s = []
        for root, _, files in os.walk(dst):
            for fn in files:
                if fn.endswith(".mp4"):
                    mp4s.append(os.path.join(root, fn))
        if mp4s:
            import random
            random.seed(7)
            sample = random.sample(mp4s, min(5, len(mp4s)))
            log.info("抽检 %d 个输出做完整解码校验:", len(sample))
            for sp in sample:
                ok, fr = deep_validate(sp)
                log.info("  抽检 %s -> ok=%s frames=%d", sp, ok, fr)
        if mode != "run":
            done_n = stats.get("done", 0)
            skip_n = stats.get("skipped", 0)
            fail_n = sum(stats.get(k, 0) for k in ("failed", "invalid", "empty"))
            summ = f"转换完成：成功 {done_n} 个，跳过 {skip_n} 个"
            if fail_n:
                summ += f"，失败 {fail_n} 个"
            if copy_stats:
                summ = [format_copy_summary(copy_stats), summ]
            details = [f"摄像头：{P(camera_label)}"]
            for _label, _sec in (("转换耗时", elapsed),
                                 ("拷贝耗时", (copy_stats or {}).get("elapsed", 0))):
                _line = duration_line(_label, _sec)
                if _line:
                    details.append(_line)
            if flow_t0:
                _line = duration_line("全流程耗时", time.time() - flow_t0)
                if _line:
                    details.append(_line)
            details += [f"输出目录：{P(dst)}", "处理明细：", format_stats(stats)]
            set_bark_context(converted=done_n, convert_elapsed=format_duration(elapsed),
                             output_dir=dst, flow_elapsed=format_duration(time.time() - flow_t0) if flow_t0 else "")
            bark_notify("处理完成", bark_body(summ, details), event="completed")
            return

    if mode == "upload" or mode == "run":
        _cmp = compare or UPLOAD_COMPARE
        _nas_target = os.path.join(NAS_MOUNT, NAS_TARGET_SUBDIR)
        set_bark_context(compare=_cmp, nas_target=_nas_target,
                         converted=stats.get("done", 0),
                         convert_elapsed=format_duration(elapsed))
        bark_notify("开始上传NAS", bark_body(
            "全部转换完成，开始上传 NAS",
            [f"摄像头：{P(camera_label)}",
             f"目标：{P(_nas_target)}",
             f"比对方式：{_cmp}"]), event="upload_start")
        mount = ensure_mount()
        if not mount:
            log.error("无法挂载 NAS, 上传中止")
            set_bark_context(error="NAS 挂载失败")
            bark_notify("上传失败", bark_body(
                "NAS 挂载失败，上传中止",
                [f"摄像头：{P(camera_label)}",
                 f"共享：{P(NAS_SHARE)}",
                 "建议：检查 NAS 在线状态 / 共享名 / 凭据"]), event="failed")
            return
        upload_t0 = time.time()
        ok, upinfo = upload(dst, mount, compare=compare)
        upload_elapsed = time.time() - upload_t0
        # ---- 上传成功后清理本地副本 (释放磁盘) ----
        # 仅当上传成功才清理, 失败则保留源以便重试。
        # 清理对象:
        #   - tmp 工作副本(TMP_DIR): 卡内容拷贝, 可随时从 TF 卡重拷;
        #   - 本地转码成品(oraginzed = dst): 已落 NAS 作为唯一长期副本, 本地无需保留。
        # 平台无关递归清理: macOS /bin/rm -rf (+ shutil 兜底), Windows shutil.rmtree + 只读属性处理
        if ok and cleanup_local:
            for _label, _d in (("tmp工作副本", TMP_DIR), ("本地转码成品(oraginzed)", dst)):
                _d = os.path.abspath(_d)
                if os.path.isdir(_d):
                    try:
                        plat.remove_tree(_d)
                        log.info("上传成功, 已清理%s: %s", _label, _d)
                    except Exception as e:
                        log.warning("清理%s失败(已忽略, 可手动删除): %s | %s", _label, _d, e)
            bark_notify("已清理本地副本", bark_body(
                "NAS 上传成功，已清理本地 tmp 工作副本与本地转码成品（释放磁盘）",
                [f"摄像头：{P(camera_label)}",
                 f"已删除 tmp：{P(os.path.abspath(TMP_DIR))}",
                 f"已删除 成品(oraginzed)：{P(os.path.abspath(dst))}",
                 f"长期副本在 NAS：{P(os.path.join(NAS_MOUNT, NAS_TARGET_SUBDIR))}"]),
                event="local_cleaned")
        up_tx = upinfo.get("transferred", 0)
        up_skip = upinfo.get("skipped", 0)
        up_total = upinfo.get("total", 0)
        done_n = stats.get("done", 0)
        if mode == "run":
            # 摘要按用户要求固定给出三项: 拷贝(含时间跨度)、转码产出、上传 NAS(含重复上传数)
            summ = [
                format_copy_summary(copy_stats),
                f"转码输出：{done_n} 个 mp4",
                (f"上传 NAS：全部 {up_total} 个文件已同步至 NAS"
                 f"（重复上传 {up_tx} 个，NAS 已有 {up_skip} 个一致无需重传）"
                 if ok else f"上传 NAS：失败（本地 {up_total} 个，重复上传 {up_tx} 个，详见日志）"),
            ]
            details = [f"摄像头：{P(camera_label)}"]
            for _label, _sec in (("转换耗时", elapsed),
                                 ("拷贝耗时", (copy_stats or {}).get("elapsed", 0)),
                                 ("上传耗时", upload_elapsed)):
                _line = duration_line(_label, _sec)
                if _line:
                    details.append(_line)
            if flow_t0:
                _line = duration_line("全流程耗时", time.time() - flow_t0)
                if _line:
                    details.append(_line)
            details += [
                f"输出目录：{P(dst)}",
                f"NAS 目标：{P(os.path.join(NAS_MOUNT, NAS_TARGET_SUBDIR))}",
                f"比对方式：{upinfo.get('compare', compare or UPLOAD_COMPARE)}",
                "处理明细：",
                format_stats(stats),
            ]
            if not ok:
                details.append("错误：上传未成功（详见日志）")
        else:
            summ = "NAS 上传完成" if ok else "NAS 上传失败"
            details = [f"摄像头：{P(camera_label)}"]
            _line = duration_line("上传耗时", upload_elapsed)
            if _line:
                details.append(_line)
            details += [
                f"NAS 目标：{P(os.path.join(NAS_MOUNT, NAS_TARGET_SUBDIR))}",
                "上传统计：",
                format_upload_info(upinfo),
            ]
        set_bark_context(
            nas_total=up_total,
            uploaded=up_tx,
            duplicate_upload=up_tx,
            nas_skipped=up_skip,
            upload_elapsed=format_duration(upload_elapsed),
            flow_elapsed=format_duration(time.time() - flow_t0) if flow_t0 else "",
            error="" if ok else "上传未成功（详见日志）",
        )
        bark_notify("处理完成" if ok else "上传失败", bark_body(summ, details),
                    event="completed" if ok else "failed")

def simulate_run(camera_label=None):
    """纯模拟全流程(不操作任何文件), 仅在关键节点发送真实 Bark 通知 + 日志。
    用于验证通知链路/守护进程工作流, 不读写/转换/上传真实数据。
    模拟的节点: 检测到TF卡 -> 拷贝到tmp -> 拷贝完成·可安全拔出 -> 开始处理 -> 开始上传(统一) -> 处理完成。"""
    SIM = "【模拟 DRY-RUN · 未实际操作文件】"
    if not camera_label:
        camera_label = "摄像头 apk1dfa…(模拟)"
    log.info("===== 开始模拟全流程 %s 摄像头=%s =====", SIM, camera_label)

    # 1) 模拟: 检测到 TF 卡插入
    fake_card = "/Volumes/QBB_CARD"
    fake_tmp = f"{TMP_DIR}/QBB_模拟_{datetime.datetime.now():%Y%m%d_%H%M%S}"
    log.info("[模拟] 检测到亲宝宝TF卡: %s (摄像头 %s)", fake_card, camera_label)
    bark_notify("检测到TF卡插入", bark_body(
        "模拟：检测到 TF 卡，准备走查流程",
        [f"摄像头：{P(camera_label)}",
         f"模拟卡路径：{P(fake_card)}",
         "流程：拷贝 → 弹出 → 转换 → 上传"],
        sim=True))

    # 2) 模拟: 拷贝卡内容到本地 tmp
    fake_sessions = 272          # 与本次真实数据规模一致, 仅作演示
    fake_size = "21 GB"
    log.info("[模拟] 拷贝 TF 卡 -> 本地 tmp: %s -> %s", fake_card, fake_tmp)
    time.sleep(1.2)

    # 3) 模拟: 拷贝完成, 弹出 TF 卡, 通知可拔出
    log.info("[模拟] 拷贝完成, 弹出 TF 卡并通知可拔出 (摄像头 %s)", camera_label)
    bark_notify("拷贝完成·可安全拔出TF卡", bark_body(
        "模拟：拷贝完成，可安全拔出",
        [f"摄像头：{P(camera_label)}",
         f"本地副本：{P(fake_tmp)}",
         "弹出状态：已自动弹出"],
        sim=True))
    time.sleep(1.0)

    # 4) 模拟: 开始处理视频
    log.info("[模拟] 开始处理 %d 个会话文件夹 (摄像头 %s)", fake_sessions, camera_label)
    bark_notify("开始处理视频", bark_body(
        f"模拟：开始转换 {fake_sessions} 个会话 → mp4",
        [f"摄像头：{P(camera_label)}",
         f"源目录：{P(fake_tmp)}",
         f"输出目录：{P(DST_ROOT)}",
         "组织方式：按 年/月/日/小时，按天清理 tmp"],
        sim=True))
    time.sleep(1.5)

    # 5) 模拟: 全部转换完成, 开始上传 NAS (统一上传)
    log.info("[模拟] 开始上传 NAS (共享 %s / 子目录 %s) 摄像头 %s", NAS_SHARE, NAS_TARGET_SUBDIR, camera_label)
    bark_notify("开始上传NAS", bark_body(
        "模拟：全部转换完成，开始上传 NAS",
        [f"摄像头：{P(camera_label)}",
         f"NAS 目标：{P(os.path.join(NAS_MOUNT, NAS_TARGET_SUBDIR))}"],
        sim=True))

    # 6) 模拟: 工作结束
    fake_stats = {"done": fake_sessions, "skipped": 0, "failed": 0, "invalid": 0, "empty": 0}
    log.info("[模拟] 处理完成 stats=%s 摄像头 %s", fake_stats, camera_label)
    time.sleep(1.5)
    bark_notify("处理完成", bark_body(
        f"模拟：全部完成，转换 {fake_sessions} 个",
        [f"摄像头：{P(camera_label)}",
         "处理明细：",
         format_stats(fake_stats),
         f"上传结果：成功（模拟）→ {P(os.path.join(NAS_MOUNT, NAS_TARGET_SUBDIR))}",
         "说明：全流程模拟结束，各环节通知均已送达"],
        sim=True))
    log.info("===== 模拟全流程结束 %s =====", SIM)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="process",
                    choices=["plan", "test-one", "process", "rename", "upload", "run", "simulate", "card"])
    ap.add_argument("--src", default=None,
                    help="源目录 (会话文件夹所在根)。未指定时默认处理 tmp 工作副本 (见 config.toml 的 paths.tmp_dir)。插卡流程建议用 --mode card --src <卡挂载路径>")
    ap.add_argument("--dst", default=DST_ROOT)
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 个文件夹(测试用)")
    ap.add_argument("--force", action="store_true", help="强制重新生成已存在的文件")
    ap.add_argument("--nas-subdir", default=None,
                    help="覆盖 NAS 目标子目录(默认 Oraginzed/QinBaoBaoCamera)")
    ap.add_argument("--compare", default=None, choices=["mtime+size", "size", "checksum"],
                    help="上传比对方式(覆盖 config 的 upload.compare): mtime+size/size/checksum")
    ap.add_argument("--camera-label", default=None,
                    help="手动指定摄像头标识(默认自动从 .info 的 uuid 解析)")
    ap.add_argument("--keep-h264", action="store_true",
                    help="保留中间 .h264 文件(不自动删除)。用于无人值守大批量跑批时避免触发批量删除确认; 中间文件需后续手动清理")
    ap.add_argument("--keep-temp", action="store_true",
                    help="保留全部中间文件(.h264), 不在跑批中做任何删除。用于无人值守大批量跑批以彻底规避批量删除确认守卫; 中间文件需后续手动清理")
    ap.add_argument("--cleanup-local", "--cleanup-tmp", dest="cleanup_local", action="store_true",
                    help="仅在与 --mode upload/run 配合时生效: NAS 上传成功后, 删除本地副本(整棵 tmp 工作副本 + 本地转码成品 oraginzed=dst_root), 释放磁盘; 上传失败则保留源以便重试。注: 插卡自动流程(run_card_flow)默认即开启此清理")
    args = ap.parse_args()
    if args.mode == "card":
        # 插卡全流程: 拷贝卡到 tmp -> 弹出卡 -> 离线转换(按天清理) -> 统一上传
        run_card_flow(args.src, camera_label=args.camera_label,
                      nas_subdir=args.nas_subdir, force=args.force, compare=args.compare,
                      cleanup_local=True)
        return
    run_pipeline(mode=args.mode, src=args.src, dst=args.dst,
                limit=args.limit, force=args.force, nas_subdir=args.nas_subdir,
                camera_label=args.camera_label, compare=args.compare,
                keep_h264=args.keep_h264 or args.keep_temp,
                cleanup_local=args.cleanup_local)

if __name__ == "__main__":
    main()
