#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
无界面端到端流程验证 (模拟 Windows 平台分支, 不触碰真实卡 / NAS / Bark)

流程: 虚拟卡 -> 增量拷贝 -> 离线转码 -> 本地 NAS 目录上传 -> 清理 tmp/oraginzed -> Bark 历史
通过 QBB_PLATFORM=win 在任意平台验证 Windows 纯 Python 管线, 使用合成 HEVC .media。
"""
import os
import sys
import json
import time
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FFMPEG = os.environ.get("QBB_FFMPEG") or (
    "/Users/ching/.workbuddy/binaries/node/workspace/node_modules/ffmpeg-static/ffmpeg"
    if sys.platform == "darwin" else shutil.which("ffmpeg") or "")


def _make_media(ffmpeg, raw_path, out_path):
    r = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "color=c=blue:s=160x120:r=20:d=0.5",
         "-c:v", "libx265", "-preset", "ultrafast",
         "-x265-params", "log-level=none", "-f", "hevc", raw_path],
        capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"合成 HEVC 失败: {r.stderr}")
    with open(raw_path, "rb") as f:
        raw = bytearray(f.read())
    # libx265 默认首帧 IDR_N_LP(type=20), 而亲宝宝流白名单为 IDR_W_RADL(type=19);
    # 将 type 20 归一化为 19, 使合成流与真实卡流一致。
    import re
    for m in re.finditer(rb"\x00\x00\x00\x01|\x00\x00\x01", bytes(raw)):
        p = m.start()
        sc = 4 if raw[p:p + 4] == b"\x00\x00\x00\x01" else 3
        hb = raw[p + sc]
        if ((hb >> 1) & 0x3f) == 20:
            raw[p + sc] = (hb & 0x81) | (19 << 1)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(b"\x00" * 24 + raw)   # 24 字节自定义头 + HEVC Annex-B 裸流


def _config_text(tmp, ffmpeg):
    return f"""
[paths]
dst_root = "{tmp}/oraginzed"
work_dir = "{tmp}/work"
tmp_dir = "{tmp}/work/tmp"
logs_dir = "{tmp}/logs"
identities_file = "{tmp}/card_identities.json"
manifest_file = "{tmp}/oraginzed/.qbb_manifest.json"

[codec]
ffmpeg = "{ffmpeg}"
header_bytes = 24
fps = 20
genuine_types = [1, 19, 32, 33, 34, 39]
audio_enabled = false

[nas]
hosts = ["127.0.0.1"]
share = "MonitorVideo"
target_subdir = "Oraginzed/QinBaoBaoCamera"
user = "monitor"
password = "dummy"
mount = "{tmp}/nas"

[bark]
keys = []
base = "https://bark.invalid"
group = "QBB Test"

[camera]
labels = {{}}

[card]
markers = ["DCIM/CHAN0"]
lock_file = "{tmp}/.qbb_watcher.lock"
eject_after_copy = false
copy_timeout = 600

[upload]
compare = "mtime+size"
"""


class E2EFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.path.isfile(FFMPEG):
            raise unittest.SkipTest("ffmpeg 不可用")

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qbb_e2e_")
        self.cfg = os.path.join(self.tmp, "config.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(_config_text(self.tmp, FFMPEG))
        self.app_cfg = os.path.join(self.tmp, "app_config.json")
        with open(self.app_cfg, "w", encoding="utf-8") as f:
            f.write("{}")
        self.raw = os.path.join(self.tmp, "raw.hevc")
        self.card = os.path.join(self.tmp, "card")
        os.makedirs(os.path.join(self.card, "DCIM", "CHAN0"), exist_ok=True)
        with open(os.path.join(self.card, "DCIM", "CHAN0", ".info"), "w", encoding="utf-8") as f:
            json.dump({"uuid": "testcamera0001"}, f)
        os.makedirs(os.path.join(self.tmp, "nas"), exist_ok=True)  # 模拟已挂载的 NAS 盘符
        self.session1 = self._add_session(1798400000)
        self.nas_target = os.path.join(self.tmp, "nas", "Oraginzed", "QinBaoBaoCamera")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _add_session(self, ts):
        rel = f"DCIM/CHAN0/2026/12/28/{ts}_0600"
        _make_media(FFMPEG, self.raw, os.path.join(self.card, rel, "0000.media"))
        return rel

    def _run_flow(self):
        """在子进程以 QBB_PLATFORM=win 跑一次完整插卡流程, 返回退出码与输出。"""
        code = (
            "import sys, json; sys.path.insert(0, %r); "
            "import qbb_pipeline as q; "
            "q.run_card_flow(%r, camera_label='测试摄像头', eject=False, cleanup_local=True); "
            "print('FLOW_OK')" % (ROOT, self.card)
        )
        env = dict(os.environ)
        env.update({
            "QBB_CONFIG": self.cfg,
            "QBB_APP_CONFIG": self.app_cfg,
            "QBB_PLATFORM": "win",
        })
        return subprocess.run([sys.executable, "-c", code], env=env,
                              capture_output=True, text=True, timeout=600)

    def _history(self):
        p = os.path.join(self.tmp, "logs", "notify_history.jsonl")
        if not os.path.isfile(p):
            return []
        with open(p, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def _mp4s(self):
        out = []
        for root, _, files in os.walk(self.nas_target):
            out += [os.path.join(root, fn) for fn in files if fn.endswith(".mp4")]
        return sorted(out)

    def test_full_flow_incremental_and_cleanup(self):
        # 1) 首次插卡: 拷贝 -> 转码 -> 上传 -> 清理
        r = self._run_flow()
        self.assertEqual(r.returncode, 0, r.stdout[-1500:] + r.stderr[-1500:])
        self.assertIn("FLOW_OK", r.stdout)
        mp4s = self._mp4s()
        self.assertEqual(len(mp4s), 1, f"NAS 应有 1 个 mp4, 实际 {mp4s}")
        self.assertTrue(os.path.getsize(mp4s[0]) > 1000)
        self.assertFalse(os.path.isdir(os.path.join(self.tmp, "work", "tmp")))
        self.assertFalse(os.path.isdir(os.path.join(self.tmp, "oraginzed")))
        events = [h["event"] for h in self._history()]
        for ev in ("card_detected", "copy_done", "completed", "upload_start",
                   "local_cleaned"):
            self.assertIn(ev, events)

        # 2) 同卡无新增: 不重复拷贝/上传
        n1 = len(self._history())
        r = self._run_flow()
        self.assertEqual(r.returncode, 0, r.stdout[-1500:] + r.stderr[-1500:])
        self.assertEqual(len(self._mp4s()), 1)
        self.assertIn("无新增/变化会话", r.stdout)

        # 3) 新增一个会话: 仅增量拷贝新会话并追加 1 个 mp4
        self._add_session(1798400600)
        r = self._run_flow()
        self.assertEqual(r.returncode, 0, r.stdout[-1500:] + r.stderr[-1500:])
        self.assertEqual(len(self._mp4s()), 2, f"应新增 1 个 mp4, 实际 {self._mp4s()}")
        self.assertGreater(len(self._history()), n1)


if __name__ == "__main__":
    unittest.main()
