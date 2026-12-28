#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
macOS 平台实现 (与历史 qbb_pipeline.py 行为逐字等价)

依赖系统工具: rsync (openrsync)、diskutil、mount_smbfs、smbutil、/bin/rm、fcntl.flock。
"""
import os
import re
import fcntl
import shutil
import subprocess
import logging
from contextlib import contextmanager

log = logging.getLogger("qbb")


def app_config_path():
    return os.path.expanduser("~/Library/Application Support/QBBMonitor/config.json")


def extra_path():
    return ":/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin"


def raise_nofile_limit():
    """供 rsync 子进程使用: 把 RLIMIT_NOFILE 软限制提到硬限制(封顶 65536)。"""
    try:
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        target = 65536 if hard == resource.RLIM_INFINITY else min(hard, 65536)
        if soft < target:
            resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
    except Exception:
        pass


def find_camera_cards(markers):
    """返回 /Volumes 下含任一 marker 的卷路径列表。"""
    try:
        vols = [os.path.join("/Volumes", d) for d in os.listdir("/Volumes")]
    except OSError:
        return []
    found = []
    for v in vols:
        if not os.path.isdir(v):
            continue
        for m in markers:
            if os.path.isdir(os.path.join(v, m)):
                found.append(v)
                break
    return found


def eject_volume(mount_point):
    """卸载(弹出)指定挂载点。优先 unmount, 失败再试 eject。"""
    for op in ("unmount", "eject"):
        r = subprocess.run(["diskutil", op, mount_point],
                           capture_output=True, text=True, timeout=60)
        if r.returncode == 0:
            log.info("已%s TF 卡: %s", "卸载" if op == "unmount" else "弹出", mount_point)
            return True
        log.warning("diskutil %s %s 失败: %s", op, mount_point, r.stderr.strip()[:200])
    return False


def is_mounted(mount_point):
    return os.path.ismount(mount_point) or (os.path.isdir(mount_point) and os.listdir(mount_point))


def try_mount(host, share, user, pw, mount_point):
    """mount_smbfs 挂载; URL 中的密码由调用方 quote。返回是否成功。"""
    url = f"//{user}:{pw}@{host}/{share}"
    log.info("尝试挂载: %s/%s", host, share)
    r = subprocess.run(["mount_smbfs", url, mount_point],
                       capture_output=True, text=True, timeout=60)
    if r.returncode == 0 and is_mounted(mount_point):
        log.info("挂载成功: %s/%s -> %s", host, share, mount_point)
        return True
    log.warning("挂载 %s/%s 失败: %s", host, share, r.stderr.strip()[:200])
    return False


def list_shares(host, user, pw):
    """smbutil view 枚举共享, 返回 [(host, share), ...]。"""
    r = subprocess.run(["smbutil", "view", f"//{user}:{pw}@{host}"],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        return []
    found = []
    for line in r.stdout.splitlines():
        m = re.match(r"\s*(\S+)\s+(Disk|IPC)\b", line)
        if m and m.group(1).upper() != "IPC$":
            found.append((host, m.group(1)))
    return found


def copy_tree(src, dst, exclude_appledouble=True, timeout=7200):
    """整目录递归拷贝 (首次全量拷贝卡内容)。"""
    cmd = ["rsync", "-a"]
    if exclude_appledouble:
        cmd.append("--exclude=._*")
    cmd += ["--timeout", str(timeout), src.rstrip("/") + "/", dst.rstrip("/") + "/"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 120,
                       preexec_fn=raise_nofile_limit)
    if r.returncode != 0:
        raise RuntimeError("拷贝卡内容失败: " +
                           (r.stderr.strip()[-300:] or f"rsync 退出码 {r.returncode}"))


def copy_selected(src, session, rels, tmp_root, tag, timeout=7200, batch=60):
    """把筛选出的会话目录分批拷到 session; rels 为相对 src 的路径列表。"""
    for bi, i in enumerate(range(0, len(rels), batch), 1):
        batch_rels = rels[i:i + batch]
        listf = os.path.join(tmp_root, f".files_from_{tag}_{bi}.txt")
        try:
            with open(listf, "w", encoding="utf-8") as f:
                for rel in batch_rels:
                    f.write(rel + "\n")
            # --files-from 隐含 --dirs 且关闭递归: -r 必须放在其之后 (openrsync 2.6.9)
            cmd = ["rsync", "-a", "--exclude=._*", "--files-from=" + listf, "-r",
                   "--timeout", str(timeout), src.rstrip("/") + "/", session.rstrip("/") + "/"]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 120,
                               preexec_fn=raise_nofile_limit)
        finally:
            try:
                os.remove(listf)
            except OSError:
                pass
        if r.returncode != 0:
            raise RuntimeError(f"拷贝卡内容失败(第 {bi}/{((len(rels) + batch - 1) // batch)} 批): " +
                               (r.stderr.strip()[-300:] or f"rsync 退出码 {r.returncode}"))
        if (len(rels) + batch - 1) // batch > 1 or bi == 1:
            log.info("增量拷贝进度: %d/%d 批完成", bi, (len(rels) + batch - 1) // batch)


def upload_tree(src, dst, compare="mtime+size"):
    """rsync 上传, 返回 (ok, info{total, transferred, skipped, compare})。"""
    extra = []
    if compare == "size":
        extra = ["--size-only"]
    elif compare == "checksum":
        extra = ["--checksum"]
    total = 0
    for root, _, files in os.walk(src):
        for fn in files:
            if fn.endswith(".mp4"):
                total += 1
    cmd = ["rsync", "-a", "--stats"] + extra + [src.rstrip("/") + "/", dst.rstrip("/") + "/"]
    log.info("上传(比对方式=%s): rsync %s -> %s", compare, src, dst)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=86400)
    info = {"total": total, "transferred": 0, "skipped": 0, "compare": compare}
    if r.returncode != 0:
        log.error("上传失败: %s", r.stderr.strip()[-400:])
        return False, info
    transferred = 0
    for line in r.stdout.splitlines():
        # 兼容 GNU rsync ("Number of regular files transferred:") 与
        # macOS openrsync 2.6.9 ("Number of files transferred:")
        m = re.search(r"Number of (?:regular )?files transferred:\s*(\d+)", line)
        if m:
            transferred = int(m.group(1))
    skipped = max(total - transferred, 0)
    info["transferred"] = transferred
    info["skipped"] = skipped
    log.info("上传完成 本地文件=%d 实际传输(含覆盖)=%d 跳过(一致)=%d (比对方式=%s)",
             total, transferred, skipped, compare)
    return True, info


def remove_tree(path):
    """目录递归删除: 先 /bin/rm -rf, 守卫拦截时 shutil.rmtree 兜底。"""
    if not path or not os.path.isdir(path):
        return
    try:
        subprocess.run(["/bin/rm", "-rf", path], check=True, timeout=600)
    except Exception as e:
        try:
            shutil.rmtree(path)
        except Exception as e2:
            log.warning("清理临时目录失败(可手动删除): %s | %s / %s", path, e, e2)


@contextmanager
def flow_lock(lock_file):
    """跨入口单实例流程锁 (fcntl.flock)。yield True 表示抢到锁。"""
    fd = None
    got = False
    try:
        fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, str(os.getpid()).encode("ascii"))
        got = True
    except OSError:
        got = False
    try:
        yield got
    finally:
        if fd is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(fd)


def acquire_listener_lock(lock_file):
    """监听脚本单实例锁, 成功返回文件对象, 失败返回 None。"""
    try:
        fd = open(lock_file, "w")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fd.write(str(os.getpid()))
        fd.flush()
        return fd
    except (OSError, IOError):
        return None


def release_listener_lock(fd, lock_file):
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
        fd.close()
        os.remove(lock_file)
    except OSError:
        pass


def process_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False
