#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
Windows 平台实现 (纯 Python 标准库 + ctypes, 无 rsync / cwRsync 依赖)

与 macOS 侧功能一一对应:
  - 盘符枚举检测相机卡 (GetLogicalDriveStringsW + DCIM/CHAN0 特征目录)
  - 真弹出 TF 卡 (DeviceIoControl IOCTL_STORAGE_EJECT_MEDIA, 不能只卸载卷)
  - SMB 挂载 (net use \\host\share /user:... /persistent:no) + net view 枚举共享
  - 增量拷贝 / 递归拷贝 (shutil.copy2 + \\?\ 长路径前缀)
  - 上传比对 (mtime+size / size / checksum) + 覆盖
  - 单实例流程锁 (msvcrt.locking 字节范围排他锁, 不删锁文件避免竞态)
  - %APPDATA%\\QBBMonitor\\config.json 配置路径
"""
import os
import re
import ctypes
import ctypes.wintypes as wt
try:
    import msvcrt
except ImportError:  # 允许在非 Windows 上导入以测试纯 Python 分支
    msvcrt = None
import shutil
import hashlib
import subprocess
import logging
from contextlib import contextmanager

log = logging.getLogger("qbb")

# ----------------------------- Win32 常量 -----------------------------
DRIVE_REMOVABLE = 2
DRIVE_FIXED = 3
DRIVE_REMOTE = 4
DRIVE_CDROM = 5
DRIVE_RAMDISK = 6

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = wt.HANDLE(-1).value

IOCTL_STORAGE_MEDIA_REMOVAL = 0x002D4804
IOCTL_STORAGE_EJECT_MEDIA = 0x002D4808
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _kernel32():
    return ctypes.windll.kernel32


def long_path(path):
    """为绝对路径加 \\\\?\\ 前缀以突破 Windows 260 字符路径限制 (非 Windows 为 no-op)。"""
    if not path or os.name != "nt":
        return path
    p = os.path.abspath(path).replace("/", "\\")
    if p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def app_config_path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "QBBMonitor", "config.json")


def extra_path():
    return ";" + ";".join([
        os.environ.get("SystemRoot", r"C:\Windows"),
        os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32"),
        os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "Wbem"),
    ])


def raise_nofile_limit():
    """Windows 无 RLIMIT_NOFILE 限制, 保留接口以便跨平台调用。"""
    return None


# ----------------------------- 相机卡检测 -----------------------------
def _logical_drives():
    k32 = _kernel32()
    k32.GetLogicalDriveStringsW.argtypes = [wt.DWORD, wt.LPWSTR]
    k32.GetLogicalDriveStringsW.restype = wt.DWORD
    buf = ctypes.create_unicode_buffer(512)
    n = k32.GetLogicalDriveStringsW(len(buf), buf)
    if not n:
        return []
    # 注意: .value 会在第一个 NUL 处截断, 必须读完整缓冲区 buf[:] 才能拿到全部盘符
    raw = buf[:]
    return [d for d in raw.split("\0") if d.strip()]


def find_camera_cards(markers):
    """枚举本地盘符, 返回含任一 marker (如 DCIM/CHAN0) 的盘符根路径列表。"""
    k32 = _kernel32()
    k32.GetDriveTypeW.argtypes = [wt.LPCWSTR]
    k32.GetDriveTypeW.restype = wt.UINT
    found = []
    for drive in _logical_drives():
        dtype = k32.GetDriveTypeW(drive)
        if dtype in (DRIVE_REMOTE, DRIVE_CDROM, DRIVE_RAMDISK):
            continue
        for m in markers:
            try:
                if os.path.isdir(long_path(os.path.join(drive, *m.split("/")))):
                    found.append(drive)
                    break
            except OSError:
                continue
    return found


# ----------------------------- 安全弹出 TF 卡 -----------------------------
def eject_volume(mount_point):
    """通过 IOCTL_STORAGE_EJECT_MEDIA 真弹出可移动介质 (仅卸载盘符不足以安全拔卡)。
    mount_point 形如 'E:\\' 或 'E:'。"""
    m = re.match(r"^([A-Za-z]):", mount_point or "")
    if not m:
        log.warning("无法识别盘符, 跳过弹卡: %s", mount_point)
        return False
    device = f"\\\\.\\{m.group(1).upper()}:"
    k32 = _kernel32()
    k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID,
                                wt.DWORD, wt.DWORD, wt.HANDLE]
    k32.CreateFileW.restype = wt.HANDLE
    k32.DeviceIoControl.argtypes = [wt.HANDLE, wt.DWORD, wt.LPVOID, wt.DWORD,
                                    wt.LPVOID, wt.DWORD, wt.LPDWORD, wt.LPVOID]
    k32.DeviceIoControl.restype = wt.BOOL

    h = k32.CreateFileW(device, GENERIC_READ | GENERIC_WRITE,
                        FILE_SHARE_READ | FILE_SHARE_WRITE, None,
                        OPEN_EXISTING, 0, None)
    if h == INVALID_HANDLE_VALUE or not h:
        err = ctypes.get_last_error()
        log.warning("打开设备失败(%s, err=%s), 无法自动弹出: %s", device, err, mount_point)
        return False
    try:
        returned = wt.DWORD()
        # PREVENT_MEDIA_REMOVAL = FALSE: 解除可能的介质锁定
        prevent = ctypes.c_ubyte(0)
        k32.DeviceIoControl(h, IOCTL_STORAGE_MEDIA_REMOVAL,
                            ctypes.byref(prevent), 1, None, 0,
                            ctypes.byref(returned), None)
        ok = k32.DeviceIoControl(h, IOCTL_STORAGE_EJECT_MEDIA,
                                 None, 0, None, 0, ctypes.byref(returned), None)
        if ok:
            log.info("已弹出 TF 卡: %s", mount_point)
        else:
            log.warning("IOCTL_STORAGE_EJECT_MEDIA 失败(err=%s): %s",
                        ctypes.get_last_error(), mount_point)
        return bool(ok)
    finally:
        k32.CloseHandle(h)


# ----------------------------- SMB (net use) -----------------------------
def is_mounted(mount_point):
    """Windows 下挂载点通常是盘符(如 Z:)。验证其存在且非本地空目录。"""
    if not mount_point:
        return False
    return os.path.isdir(long_path(mount_point))


def try_mount(host, share, user, pw, mount_point):
    """net use <盘符>: \\\\host\\share /user:<user> <pw> /persistent:no"""
    drive = mount_point.rstrip("\\/")
    if len(drive) == 2 and drive[1] == ":":
        drive += "\\"
    unc = f"\\\\{host}\\{share}"
    cmd = ["net", "use", drive, unc, f"/user:{user}", pw, "/persistent:no"]
    log.info("尝试挂载: %s -> %s", unc, drive)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as e:
        log.warning("执行 net use 失败: %s", e)
        return False
    if r.returncode == 0 and is_mounted(drive):
        log.info("挂载成功: %s -> %s", unc, drive)
        return True
    log.warning("挂载 %s 失败: %s", unc, (r.stderr or r.stdout).strip()[:200])
    return False


def list_shares(host, user, pw):
    """net view \\\\host /all 枚举共享, 返回 [(host, share), ...]。"""
    cmd = ["net", "view", f"\\\\{host}", "/all"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as e:
        log.warning("执行 net view 失败: %s", e)
        return []
    if r.returncode != 0:
        return []
    found = []
    for line in r.stdout.splitlines():
        m = re.match(r"^\s*(\S+)\s+(Disk|磁盘)\s+", line, re.IGNORECASE)
        if m and m.group(1).upper() != "IPC$":
            found.append((host, m.group(1)))
    return found


# ----------------------------- 拷贝 / 上传 / 清理 -----------------------------
def _skip_appledouble(fn):
    return fn.startswith("._")


def _copy_file(src, dst):
    """复制单文件, 保留 mtime; 长路径 + 只读属性兜底。"""
    lp_src, lp_dst = long_path(src), long_path(dst)
    if os.path.exists(lp_dst):
        try:
            os.chmod(lp_dst, 0o666)
        except OSError:
            pass
    shutil.copy2(lp_src, lp_dst)


def _copy_dir_contents(src, dst, exclude_appledouble=True):
    """递归复制 src 下所有内容到 dst (含空目录), 保持相对结构。"""
    os.makedirs(long_path(dst), exist_ok=True)
    src_lp = long_path(src)
    for name in os.listdir(src_lp):
        if exclude_appledouble and _skip_appledouble(name):
            continue
        s = os.path.join(src_lp, name)
        d = os.path.join(long_path(dst), name)
        if os.path.isdir(s):
            _copy_dir_contents(s, d, exclude_appledouble=exclude_appledouble)
        elif os.path.isfile(s):
            _copy_file(s, d)
    # 同步目录 mtime, 使上传端 mtime+size 比对与源一致
    try:
        shutil.copystat(src_lp, long_path(dst))
    except OSError:
        pass


def copy_tree(src, dst, exclude_appledouble=True, timeout=7200):
    """整目录递归拷贝 (首次全量拷贝卡内容)。"""
    log.info("拷贝 TF 卡 DCIM -> 本地 tmp: %s -> %s", src, dst)
    _copy_dir_contents(src, dst, exclude_appledouble=exclude_appledouble)


def copy_selected(src, session, rels, tmp_root, tag, timeout=7200, batch=60):
    """把筛选出的会话目录拷到 session; rels 为相对 src 的路径列表。
    Windows 侧不依赖 rsync --files-from, 直接按清单逐会话 shutil.copy2。"""
    total = len(rels)
    for bi, i in enumerate(range(0, total, batch), 1):
        for rel in rels[i:i + batch]:
            s = os.path.join(src, *rel.replace("\\", "/").split("/"))
            d = os.path.join(session, *rel.replace("\\", "/").split("/"))
            if os.path.isdir(long_path(s)):
                _copy_dir_contents(s, d, exclude_appledouble=True)
            elif os.path.isfile(long_path(s)):
                os.makedirs(long_path(os.path.dirname(d)), exist_ok=True)
                _copy_file(s, d)
        if total > batch or bi == 1:
            log.info("增量拷贝进度: %d/%d 批完成", bi, (total + batch - 1) // batch)


def _same_file(a, b, compare):
    """按配置比对方式判断两文件是否一致。"""
    try:
        sa, sb = os.stat(long_path(a)), os.stat(long_path(b))
    except OSError:
        return False
    if compare == "size":
        return sa.st_size == sb.st_size
    if compare == "checksum":
        if sa.st_size != sb.st_size:
            return False
        ha = hashlib.sha256()
        hb = hashlib.sha256()
        with open(long_path(a), "rb") as fa, open(long_path(b), "rb") as fb:
            while True:
                ba = fa.read(1024 * 1024)
                bb = fb.read(1024 * 1024)
                if not ba and not bb:
                    break
                ha.update(ba)
                hb.update(bb)
        return ha.digest() == hb.digest()
    # mtime+size (rsync 默认语义, 容忍 1 秒时间戳取整误差)
    return sa.st_size == sb.st_size and abs(sa.st_mtime - sb.st_mtime) <= 1.0


def upload_tree(src, dst, compare="mtime+size"):
    """把 src 下所有 mp4 同步到 dst, 一致跳过, 不一致覆盖。
    返回 (ok, info{total, transferred, skipped, compare})。"""
    total = transferred = skipped = 0
    try:
        os.makedirs(long_path(dst), exist_ok=True)
        for root, _, files in os.walk(long_path(src)):
            for fn in files:
                if not fn.endswith(".mp4"):
                    continue
                total += 1
                s = os.path.join(root, fn)
                rel = os.path.relpath(s, long_path(src))
                d = os.path.join(long_path(dst), rel)
                if os.path.isfile(d) and _same_file(s, d, compare):
                    skipped += 1
                    continue
                os.makedirs(os.path.dirname(d), exist_ok=True)
                _copy_file(s, d)
                transferred += 1
    except OSError as e:
        log.error("上传失败: %s", e)
        return False, {"total": total, "transferred": transferred,
                       "skipped": skipped, "compare": compare}
    info = {"total": total, "transferred": transferred,
            "skipped": skipped, "compare": compare}
    log.info("上传完成 本地文件=%d 实际传输(含覆盖)=%d 跳过(一致)=%d (比对方式=%s)",
             total, transferred, skipped, compare)
    return True, info


def remove_tree(path):
    """递归删除目录, 先清除只读属性 (Windows 拷贝的卡文件可能带只读位)。"""
    if not path or not os.path.isdir(long_path(path)):
        return
    lp = long_path(path)
    for root, dirs, files in os.walk(lp):
        for fn in files:
            try:
                os.chmod(os.path.join(root, fn), 0o666)
            except OSError:
                pass
    shutil.rmtree(lp)


# ----------------------------- 单实例锁 -----------------------------
def _lock_byte(fh):
    fd = fh.fileno() if hasattr(fh, "fileno") else fh
    if msvcrt is None:
        # 仅在非 Windows 上强制 QBB_PLATFORM=win 做端到端验证时使用 flock 等价模拟
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return
    # 确保文件至少 1 字节, 供 msvcrt.locking 锁定第 0 字节
    try:
        if os.fstat(fd).st_size == 0:
            os.write(fd, b" ")
    except OSError:
        pass
    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)


def _unlock_byte(fh):
    fd = fh.fileno() if hasattr(fh, "fileno") else fh
    try:
        if msvcrt is None:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
        else:
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


@contextmanager
def flow_lock(lock_file):
    """跨入口单实例流程锁 (msvcrt.locking)。yield True 表示抢到锁。

    使用 os.open 裸文件描述符而非 Python 文件对象: 抢锁失败时若用带缓冲的
    open('a+b'), 关闭时的 flush 会写被他人锁定的字节而抛 PermissionError。
    """
    fd = None
    got = False
    try:
        os.makedirs(os.path.dirname(os.path.abspath(lock_file)), exist_ok=True)
        fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o644)
        _lock_byte(fd)
        data = str(os.getpid()).encode("ascii")
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, data)
        # 不 truncate 到 0: 保留第 0 字节作为锁字节; 仅按 PID 长度截断即可
        os.ftruncate(fd, len(data))
        got = True
    except OSError:
        got = False
    try:
        yield got
    finally:
        if fd is not None:
            if got:
                _unlock_byte(fd)
            try:
                os.close(fd)
            except OSError:
                pass


def acquire_listener_lock(lock_file):
    """监听脚本单实例锁, 成功返回文件对象, 失败返回 None。"""
    fh = None
    try:
        os.makedirs(os.path.dirname(os.path.abspath(lock_file)), exist_ok=True)
        fh = open(lock_file, "a+b")
        _lock_byte(fh)
        fh.seek(0)
        fh.truncate(0)
        fh.write(str(os.getpid()).encode("ascii"))
        fh.flush()
        return fh
    except OSError:
        if fh is not None:
            fh.close()
        return None


def release_listener_lock(fh, lock_file):
    try:
        _unlock_byte(fh)
        fh.close()
        os.remove(lock_file)
    except OSError:
        pass


def process_alive(pid):
    try:
        k32 = _kernel32()
        k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.OpenProcess.restype = wt.HANDLE
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if h:
            k32.CloseHandle(h)
            return True
        return False
    except (OSError, ValueError):
        return False
