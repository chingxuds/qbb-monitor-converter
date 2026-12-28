#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分析单个 .media 文件的字节结构, 定位视频/音频的复用方式。"""
import sys, os, math
from collections import Counter

HEADER = 24

def entropy(b):
    if not b: return 0.0
    cnt = [0]*256
    for x in b: cnt[x]+=1
    n=len(b); e=0.0
    for c in cnt:
        if c:
            p=c/n; e-=p*math.log2(p)
    return e

def main():
    path = sys.argv[1]
    blk = 1024
    with open(path,'rb') as f:
        head = f.read(HEADER)
        payload = f.read()
    print(f"file={os.path.basename(path)} header={len(head)} payload={len(payload)}")
    print("header hex:", head.hex())
    # 熵剖面: 每 1KB 窗口的偶数/奇数字节熵
    n=len(payload)
    wins=[]
    for s in range(0, n-blk, blk):
        chunk=payload[s:s+blk]
        m=len(chunk)//2*2
        even=chunk[0:m:2]; odd=chunk[1:m:2]
        ee=entropy(even); oe=entropy(odd)
        msb=min(ee,oe); lsb=max(ee,oe)
        wins.append((s, msb, lsb))
    # 统计低熵窗口(旧判据 msb<6 & lsb<4)
    low=[w for w in wins if w[1]<6.0 and w[2]<4.0]
    print(f"windows={len(wins)} low(old-criterion)={len(low)} low_bytes={len(low)*blk}")
    # 打印每 8 个窗口的熵(压缩展示)
    print("pos(kb) msb  lsb  | classified")
    for i in range(0,len(wins),8):
        w=wins[i]
        tag = "AUD" if (w[1]<6.0 and w[2]<4.0) else "vid"
        print(f"{w[0]//1024:6d} {w[1]:.2f} {w[2]:.2f}  {tag}")
    # 整体熵
    print(f"overall entropy(even)={entropy(payload[0:n:2]):.3f} (odd)={entropy(payload[1:n:2]):.3f}")
    print(f"overall entropy(all)={entropy(payload):.3f}")
    # 前端/后端各 64KB 的熵, 看是否分section
    for label,off in [("first64k",0),("mid64k",n//2-32768),("last64k",n-65536)]:
        if off<0: off=0
        seg=payload[off:off+65536]
        print(f"{label}: ent_all={entropy(seg):.3f} ent_even={entropy(seg[0:len(seg):2]):.3f} ent_odd={entropy(seg[1:len(seg):2]):.3f}")

if __name__=="__main__":
    main()
