#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
平台抽象层回归测试

覆盖:
  - macOS / Windows 两侧 copy_tree / copy_selected / upload_tree / remove_tree / flow_lock
  - Windows 侧 Win32 弹卡、盘符枚举、配置路径、长路径 (通过 mock kernel32)
  - 在 macOS 上可用 QBB_PLATFORM=win 验证 Windows 纯 Python 分支, 不影响真实服务
"""
import os
import sys
import time
import shutil
import tempfile
import unittest
from unittest import mock
from contextlib import nullcontext as _nullcontext

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)


def _write(path, content, mtime=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


class WinPurePythonTest(unittest.TestCase):
    """QBB_PLATFORM=win 下测试与 Win32 无关的纯 Python 逻辑。"""

    @classmethod
    def setUpClass(cls):
        os.environ["QBB_PLATFORM"] = "win"
        for mod in list(sys.modules):
            if mod.startswith("qbb_platform"):
                del sys.modules[mod]
        import qbb_platform as plat
        cls.plat = plat
        cls.win = plat.impl

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("QBB_PLATFORM", None)
        for mod in list(sys.modules):
            if mod.startswith("qbb_platform"):
                del sys.modules[mod]

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qbb_plat_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_app_config_path_uses_appdata(self):
        with mock.patch.dict(os.environ, {"APPDATA": os.path.join(self.tmp, "AppData")}):
            self.assertEqual(
                self.win.app_config_path(),
                os.path.join(self.tmp, "AppData", "QBBMonitor", "config.json"))

    def test_long_path_idempotent(self):
        p = os.path.join(self.tmp, "a", "b")
        if os.name != "nt":
            # 模拟 Windows (os.name + ntpath) 验证 \\?\ 前缀与幂等性
            import ntpath
            with mock.patch.object(self.win.os, "name", "nt"), \
                 mock.patch.object(self.win.os, "path", ntpath):
                lp = self.win.long_path(p)
                self.assertTrue(lp.startswith("\\\\?\\"))
                self.assertEqual(self.win.long_path(lp), lp)
            self.assertEqual(self.win.long_path(p), p)
        else:
            lp = self.win.long_path(p)
            self.assertTrue(lp.startswith("\\\\?\\"))
            self.assertEqual(self.win.long_path(lp), lp)

    def test_copy_tree_and_apple_double_skip(self):
        src = os.path.join(self.tmp, "card", "DCIM", "CHAN0")
        _write(os.path.join(src, "1790000000_0600", "0000.media"), "video-1")
        _write(os.path.join(src, "1790000000_0600", "._0000.media"), "junk")
        _write(os.path.join(src, "1790000600_0600", "0000.media"), "video-2")
        mtime = time.time() - 3600
        os.utime(os.path.join(src, "1790000000_0600", "0000.media"), (mtime, mtime))
        dst = os.path.join(self.tmp, "tmp", "QBB_cam")
        self.win.copy_tree(os.path.join(self.tmp, "card", "DCIM"), dst)
        self.assertTrue(os.path.isfile(os.path.join(dst, "CHAN0", "1790000000_0600", "0000.media")))
        self.assertFalse(os.path.exists(os.path.join(dst, "CHAN0", "1790000000_0600", "._0000.media")))
        self.assertAlmostEqual(
            os.stat(os.path.join(dst, "CHAN0", "1790000000_0600", "0000.media")).st_mtime,
            mtime, delta=1)

    def test_copy_selected_incremental(self):
        src = os.path.join(self.tmp, "card")
        rels = ["DCIM/CHAN0/1790000000_0600", "DCIM/CHAN0/1790000600_0600"]
        for rel in rels:
            _write(os.path.join(src, rel, "0000.media"), rel)
        _write(os.path.join(src, "DCIM/CHAN0/1790001200_0600", "0000.media"), "old")
        session = os.path.join(self.tmp, "session")
        self.win.copy_selected(src, session, rels, self.tmp, "20261228_093000")
        self.assertTrue(os.path.isfile(os.path.join(session, rels[0], "0000.media")))
        self.assertTrue(os.path.isfile(os.path.join(session, rels[1], "0000.media")))
        self.assertFalse(os.path.exists(os.path.join(session, "DCIM/CHAN0/1790001200_0600")))

    def test_upload_tree_compare_modes(self):
        src = os.path.join(self.tmp, "organized")
        dst = os.path.join(self.tmp, "nas", "QinBaoBaoCamera")
        _write(os.path.join(src, "2026", "12", "27", "a.mp4"), "A" * 100)
        # 首次上传: 全部传输
        ok, info = self.win.upload_tree(src, dst, "mtime+size")
        self.assertTrue(ok)
        self.assertEqual((info["total"], info["transferred"], info["skipped"]), (1, 1, 0))
        # 再次上传: 一致跳过
        ok, info = self.win.upload_tree(src, dst, "mtime+size")
        self.assertTrue(ok)
        self.assertEqual((info["transferred"], info["skipped"]), (0, 1))
        # size 比对: 内容变但长度不变 -> 跳过
        _write(os.path.join(src, "2026", "12", "27", "a.mp4"), "B" * 100)
        ok, info = self.win.upload_tree(src, dst, "size")
        self.assertEqual((info["transferred"], info["skipped"]), (0, 1))
        # checksum 比对: 内容变 -> 覆盖
        ok, info = self.win.upload_tree(src, dst, "checksum")
        self.assertEqual((info["transferred"], info["skipped"]), (1, 0))
        with open(os.path.join(dst, "2026", "12", "27", "a.mp4"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "B" * 100)

    def test_remove_tree_readonly(self):
        d = os.path.join(self.tmp, "junk", "sub")
        p = os.path.join(d, "ro.media")
        _write(p, "x")
        os.chmod(p, 0o444)
        self.win.remove_tree(d)
        self.assertFalse(os.path.exists(d))

    def test_flow_lock_mutual_exclusion(self):
        """验证 flow_lock 互斥与 PID 写入 (Windows 用真实 msvcrt, 其它平台用 flock 模拟)。"""
        lock_path = os.path.join(self.tmp, "work", ".qbb_flow.lock")
        ctx = _nullcontext()
        if os.name != "nt":
            import fcntl as _fcntl

            def _fd(fh):
                return fh if isinstance(fh, int) else fh.fileno()

            def _lock(fh):
                fd = _fd(fh)
                if os.fstat(fd).st_size == 0:
                    os.write(fd, b" ")
                _fcntl.flock(fd, _fcntl.LOCK_EX | _fcntl.LOCK_NB)

            def _unlock(fh):
                _fcntl.flock(_fd(fh), _fcntl.LOCK_UN)

            ctx = mock.patch.multiple(self.win, _lock_byte=_lock, _unlock_byte=_unlock)

        with ctx:
            with self.win.flow_lock(lock_path) as got:
                self.assertTrue(got)
                with self.win.flow_lock(lock_path) as got2:
                    self.assertFalse(got2)
            # Windows 的 msvcrt.locking 在持锁期间禁止其他句柄读该文件,
            # 因此释放锁之后再验证 PID 内容 (跨平台语义一致)。
            with open(lock_path, encoding="ascii") as f:
                self.assertEqual(int(f.read()), os.getpid())
            # 释放后可再次获取
            with self.win.flow_lock(lock_path) as got3:
                self.assertTrue(got3)

    def test_eject_volume_calls_ioctl(self):
        """验证 Win32 真弹出调用顺序与 IOCTL 常量。"""
        fake_k32 = mock.MagicMock()
        fake_k32.CreateFileW.return_value = 123
        fake_k32.DeviceIoControl.return_value = 1
        with mock.patch.object(self.win, "_kernel32", return_value=fake_k32):
            self.assertTrue(self.win.eject_volume("E:\\"))
        self.assertEqual(fake_k32.CreateFileW.call_args[0][0], "\\\\.\\E:")
        ioctls = [c[0][1] for c in fake_k32.DeviceIoControl.call_args_list]
        self.assertEqual(ioctls, [self.win.IOCTL_STORAGE_MEDIA_REMOVAL,
                                  self.win.IOCTL_STORAGE_EJECT_MEDIA])
        fake_k32.CloseHandle.assert_called_once_with(123)

    def test_find_camera_cards_with_mock_drives(self):
        card = os.path.join(self.tmp, "fake_card_root")
        _write(os.path.join(card, "DCIM", "CHAN0", "x"), "1")
        fake_k32 = mock.MagicMock()
        def _fill_drives(n, buf):
            s = "C:\\\0E:\\\0\0"
            buf[:len(s)] = s
            return len(s)
        fake_k32.GetLogicalDriveStringsW.side_effect = _fill_drives
        fake_k32.GetDriveTypeW.side_effect = lambda d: (
            self.win.DRIVE_FIXED if d == "C:\\" else self.win.DRIVE_REMOVABLE)
        with mock.patch.object(self.win, "_kernel32", return_value=fake_k32), \
             mock.patch.object(self.win, "find_camera_cards", wraps=self.win.find_camera_cards):
            # 盘符 E: 在 macOS 不存在 -> 用 path.join 映射替换验证逻辑
            orig_join = os.path.join
            def _join(a, *rest):
                if a == "E:\\":
                    return orig_join(card, *rest)
                return orig_join(a, *rest)
            with mock.patch.object(os.path, "join", side_effect=_join):
                cards = self.win.find_camera_cards(["DCIM/CHAN0"])
        self.assertEqual(cards, ["E:\\"])


@unittest.skipUnless(sys.platform == "darwin", "macOS 分支回归仅在 macOS 运行")
class MacRegressionTest(unittest.TestCase):
    """macOS 分支与历史行为一致性。"""

    @classmethod
    def setUpClass(cls):
        os.environ.pop("QBB_PLATFORM", None)
        for mod in list(sys.modules):
            if mod.startswith("qbb_platform"):
                del sys.modules[mod]
        import qbb_platform as plat
        cls.plat = plat

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qbb_mac_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_app_config_path_unchanged(self):
        self.assertEqual(
            self.plat.app_config_path(),
            os.path.expanduser("~/Library/Application Support/QBBMonitor/config.json"))

    def test_copy_upload_remove_with_rsync(self):
        if not shutil.which("rsync"):
            self.skipTest("rsync 不可用")
        card = os.path.join(self.tmp, "card", "DCIM")
        _write(os.path.join(card, "CHAN0", "1790000000_0600", "0000.media"), "video")
        _write(os.path.join(card, "CHAN0", "1790000000_0600", "._0000.media"), "junk")
        session = os.path.join(self.tmp, "session")
        self.plat.copy_selected(os.path.join(self.tmp, "card"), session,
                                ["DCIM/CHAN0/1790000000_0600"], self.tmp, "t")
        self.assertTrue(os.path.isfile(
            os.path.join(session, "DCIM", "CHAN0", "1790000000_0600", "0000.media")))
        self.assertFalse(os.path.exists(
            os.path.join(session, "DCIM", "CHAN0", "1790000000_0600", "._0000.media")))
        src = os.path.join(self.tmp, "organized")
        _write(os.path.join(src, "2026", "a.mp4"), "MP4")
        dst = os.path.join(self.tmp, "nas")
        ok, info = self.plat.upload_tree(src, dst, "size")
        self.assertTrue(ok)
        self.assertEqual((info["transferred"], info["skipped"]), (1, 0))
        self.plat.remove_tree(dst)
        self.assertFalse(os.path.exists(dst))

    def test_flow_lock(self):
        lock = os.path.join(self.tmp, ".qbb_flow.lock")
        with self.plat.flow_lock(lock) as got:
            self.assertTrue(got)
            with self.plat.flow_lock(lock) as got2:
                self.assertFalse(got2)


if __name__ == "__main__":
    unittest.main()
