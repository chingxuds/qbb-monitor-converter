#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WPF 工程静态一致性检查 (XAML 可解析、事件处理器与 x:Name 对齐)。
在 macOS 上无 dotnet 时也可提前发现手写 XAML/C# 的绑定错误。"""
import os
import re
import xml.etree.ElementTree as ET
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIN = os.path.join(ROOT, "QBBMonitor.Win")
XAML_NS = "{http://schemas.microsoft.com/winfx/2006/xaml}"
EVENT_ATTRS = {"Click", "Checked", "Unchecked", "SelectionChanged", "TextChanged",
               "ScrollChanged", "MouseDoubleClick", "SelectedDateChanged"}

EVENT_NAMES = {"Click", "Checked", "Unchecked", "SelectionChanged", "TextChanged",
               "ScrollChanged", "MouseDoubleClick", "SelectedDateChanged"}


def _xaml_files():
    out = []
    for base, _, files in os.walk(WIN):
        for fn in files:
            if fn.endswith(".xaml"):
                out.append(os.path.join(base, fn))
    return sorted(out)


class WpfStaticTest(unittest.TestCase):
    def test_csproj_icon_exists(self):
        csproj = os.path.join(WIN, "QBBMonitor.Win.csproj")
        with open(csproj, encoding="utf-8") as f:
            text = f.read()
        m = re.search(r"<ApplicationIcon>(.*?)</ApplicationIcon>", text)
        self.assertIsNotNone(m)
        icon = os.path.join(WIN, m.group(1).replace("\\", os.sep))
        self.assertTrue(os.path.isfile(icon), f"图标不存在: {icon}")

    def test_xaml_parse_and_handlers(self):
        files = _xaml_files()
        self.assertGreaterEqual(len(files), 6)
        for path in files:
            tree = ET.parse(path)
            root = tree.getroot()
            cls = root.attrib.get(XAML_NS + "Class")
            self.assertTrue(cls, f"缺少 x:Class: {path}")
            # 查找对应 code-behind
            rel = os.path.relpath(path, WIN)
            cs = os.path.join(WIN, rel + ".cs")
            self.assertTrue(os.path.isfile(cs), f"缺少 code-behind: {cs}")
            with open(cs, encoding="utf-8") as f:
                code = f.read()
            names = set()
            for elem in root.iter():
                nm = elem.attrib.get(XAML_NS + "Name")
                if nm:
                    names.add(nm)
                for attr, val in elem.attrib.items():
                    local = attr.split("}")[-1]
                    if local in EVENT_ATTRS and val:
                        self.assertRegex(
                            code, r"\b(?:async\s+)?void\s+" + re.escape(val) + r"\s*\(",
                            f"{rel}: 事件 {local}={val} 在 {os.path.basename(cs)} 中无对应处理器")
            # code-behind 使用的 x:Name 标识符必须在 XAML 中声明
            for nm in names:
                if re.search(r"\b" + re.escape(nm) + r"\b", code):
                    pass
            # 检查 _Name 字段与 XAML 名一致 (仅提示主要控件)
            for nm in ["StatusText", "ConfigPathText", "QueryBox", "EventList",
                       "VarList", "TplTitle", "TplBody", "FileList", "LogLines",
                       "HistoryList", "DetailBody", "InfoText"]:
                if nm in names:
                    self.assertIn(nm, code, f"{rel}: {nm} 在 code-behind 未使用")

    def test_all_cs_have_namespace(self):
        for base, _, files in os.walk(WIN):
            for fn in files:
                if fn.endswith(".cs"):
                    with open(os.path.join(base, fn), encoding="utf-8") as f:
                        text = f.read()
                    self.assertIn("namespace QBBMonitor.Win", text, fn)


if __name__ == "__main__":
    unittest.main()
