#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""桥接层分页/筛选/级别识别回归测试 (与 Swift HistoryStore/LogStore 语义对齐)"""
import os
import sys
import json
import shutil
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import qbb_app_bridge as bridge


class BridgeFilterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qbb_bridge_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_log_level_aliases(self):
        self.assertEqual(bridge.log_level_of("2026-12-27 20:00:00 [INFO] qbb: ok"), "Info")
        self.assertEqual(bridge.log_level_of("2026-12-27 20:00:00 [Warnning] x"), "Warn")
        self.assertEqual(bridge.log_level_of("2026-12-27 20:00:00 [warning] x"), "Warn")
        self.assertEqual(bridge.log_level_of("2026-12-27 20:00:00 [ERROR] x"), "Error")
        self.assertEqual(bridge.log_level_of("2026-12-27 20:00:00 DEBUG: x"), "Debug")
        self.assertEqual(bridge.log_level_of("2026-12-27 20:00:00 无层级信息"), "None")

    def test_time_window_cross_midnight(self):
        self.assertTrue(bridge.time_window_contains("23:30", "22:00", "06:00"))
        self.assertTrue(bridge.time_window_contains("02:00", "22:00", "06:00"))
        self.assertFalse(bridge.time_window_contains("12:00", "22:00", "06:00"))
        self.assertTrue(bridge.time_window_contains("09:15", "09:00", "09:30"))
        self.assertFalse(bridge.time_window_contains("09:45", "09:00", "09:30"))
        self.assertTrue(bridge.time_window_contains("12:00", None, None))

    def test_history_page_and_filters(self):
        p = os.path.join(self.tmp, "notify_history.jsonl")
        recs = [
            {"time": "2026-12-26 23:50:00", "event": "completed", "title": "完成A", "body": "复制 10", "sent": True},
            {"time": "2026-12-27 01:10:00", "event": "failed", "title": "失败B", "body": "错误", "sent": True},
            {"time": "2026-12-27 20:30:00", "event": "copy_done", "title": "拷贝完成", "body": "复制 5", "sent": True},
            {"time": "2026-12-27 23:20:00", "event": "completed", "title": "完成C", "body": "复制 3", "sent": True},
        ]
        with open(p, "w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        r = bridge.load_history_page(self.tmp)
        self.assertEqual(r["total"], 4)
        self.assertEqual([x["title"] for x in r["items"]], ["完成C", "拷贝完成", "失败B", "完成A"])
        self.assertEqual(r["items"][0]["id"], "3_2026-12-27 23:20:00_completed")
        # 分页
        r = bridge.load_history_page(self.tmp, offset=1, limit=2)
        self.assertEqual([x["title"] for x in r["items"]], ["拷贝完成", "失败B"])
        self.assertEqual(r["total"], 4)
        # 日期 + 时间 + 关键词
        r = bridge.load_history_page(self.tmp, from_date="2026-12-27",
                                     from_time="22:00", to_time="06:00")
        self.assertEqual([x["title"] for x in r["items"]], ["完成C", "失败B"])
        r = bridge.load_history_page(self.tmp, query="复制")
        self.assertEqual(r["total"], 3)

    def test_log_page_order_pagination_and_filters(self):
        p = os.path.join(self.tmp, "big.log")
        lines = []
        for i in range(1, 401):
            day = "2026-12-26" if i <= 100 else "2026-12-27"
            hm = f"{i % 24:02d}:{i % 60:02d}"
            lvl = "INFO" if i % 5 else "WARNNING"
            lines.append(f"{day} {hm}:00 [{lvl}] qbb: line-{i}")
        with open(p, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        r = bridge.read_log_page(p, offset=0, limit=50)
        self.assertEqual(len(r["lines"]), 50)
        self.assertTrue(r["hasMore"])
        self.assertIn("line-400", r["lines"][0])
        r2 = bridge.read_log_page(p, offset=50, limit=50)
        self.assertIn("line-350", r2["lines"][0])
        # 末尾页 hasMore=False
        r_end = bridge.read_log_page(p, offset=380, limit=50)
        self.assertFalse(r_end["hasMore"])
        self.assertEqual(len(r_end["lines"]), 20)
        # 级别筛选 (Warn 兼容 Warnning)
        rw = bridge.read_log_page(p, limit=10, levels=["Warn"])
        self.assertTrue(all("[WARNNING]" in x for x in rw["lines"]))
        self.assertTrue(rw["hasMore"])
        # 日期筛选 (to_date) + from_date 提前终止
        rd = bridge.read_log_page(p, limit=400, to_date="2026-12-26")
        self.assertEqual(len(rd["lines"]), 100)
        self.assertFalse(rd["hasMore"])
        rd2 = bridge.read_log_page(p, limit=400, from_date="2026-12-27")
        self.assertEqual(len(rd2["lines"]), 300)
        self.assertFalse(rd2["hasMore"])
        # 文本筛选
        rq = bridge.read_log_page(p, limit=5, query="line-399")
        self.assertEqual(len(rq["lines"]), 1)
        self.assertIn("line-399", rq["lines"][0])

    def test_cli_import_config(self):
        import subprocess
        target = os.path.join(self.tmp, "QBBMonitor", "config.json")
        env = dict(os.environ, QBB_APP_CONFIG=target)
        payload = json.dumps({"cardMarker": "DCIM/CHAN0", "barkBase": "https://bark.example"})
        r = subprocess.run([sys.executable, os.path.join(ROOT, "qbb_app_bridge.py"),
                            "import-config"], input=payload, text=True,
                           capture_output=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(target))
        with open(target, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["barkBase"], "https://bark.example")


if __name__ == "__main__":
    unittest.main()
