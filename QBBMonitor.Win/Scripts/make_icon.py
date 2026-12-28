#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 Windows 托盘/应用图标 Assets/tray.ico (32x32 摄像头 + 绿色状态点)。"""
import os
import struct

S = 32
px = [[(0, 0, 0, 0) for _ in range(S)] for _ in range(S)]  # (B,G,R,A)


def rect(x0, y0, x1, y1, bgra):
    for y in range(max(0, y0), min(S, y1 + 1)):
        for x in range(max(0, x0), min(S, x1 + 1)):
            px[y][x] = bgra


def circle(cx, cy, r, bgra):
    for y in range(max(0, int(cy - r - 1)), min(S, int(cy + r + 2))):
        for x in range(max(0, int(cx - r - 1)), min(S, int(cx + r + 2))):
            if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                px[y][x] = bgra


def line(x0, y0, x1, y1, bgra, w=1):
    steps = max(abs(x1 - x0), abs(y1 - y0), 1)
    for i in range(steps + 1):
        x = round(x0 + (x1 - x0) * i / steps)
        y = round(y0 + (y1 - y0) * i / steps)
        rect(x, y, x + w - 1, y + w - 1, bgra)


DARK = (59, 41, 30, 255)     # BGR 深灰蓝 #1E293B
LENS = (184, 163, 148, 255)  # #94A3B8
PUPIL = (42, 23, 15, 255)    # #0F172A
GREEN = (74, 163, 22, 255)   # #16A34A
WHITE = (255, 255, 255, 255)

# 摄像头机身
rect(4, 10, 23, 23, DARK)
# 镜头突出梯形
for y in range(10, 24):
    t = abs(y - 17) / 7
    x_start = 24
    x_end = round(24 + 6 * (1 - t))
    rect(x_start, y, x_end, y, DARK)
# 镜头
circle(13.5, 16.5, 5, LENS)
circle(13.5, 16.5, 2.2, PUPIL)
# 支架
line(10, 24, 7, 28, DARK, 2)
line(17, 24, 20, 28, DARK, 2)
line(5, 28, 22, 28, DARK, 2)
# 右上角监听状态点
circle(26, 7, 5.5, WHITE)
circle(26, 7, 4.5, GREEN)

# XOR 位图 (bottom-up, BGRA)
xor = bytearray()
for y in range(S - 1, -1, -1):
    for x in range(S):
        xor += bytes(px[y][x])
# AND 掩码 (全 0 = 不透明由 alpha 决定)
and_mask = bytes(S * 4)

bmp_header = struct.pack("<IiiHHIIiiII", 40, S, S * 2, 1, 32, 0,
                         len(xor) + len(and_mask), 0, 0, 0, 0)
image = bmp_header + bytes(xor) + and_mask
ico = struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", S, S, 0, 0, 1, 32, len(image), 22) + image

out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Assets", "tray.ico")
os.makedirs(os.path.dirname(out), exist_ok=True)
with open(out, "wb") as f:
    f.write(ico)
print("written", out, len(ico))
