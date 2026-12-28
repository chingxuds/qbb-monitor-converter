#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 payload 中"纯低熵"连续区段(疑似文本)完整 dump 为 ASCII, 判断是否是音频的数值数组。"""
import sys, os, re

HEADER=24
def entropy(b):
    from collections import Counter
    if not b: return 0.0
    c=Counter(b); n=len(b); e=0.0
    for v in c.values():
        p=v/n; e-=p*math.log2(p) if (p:=v/n) else 0
    return e
import math

def main():
    path=sys.argv[1]
    with open(path,'rb') as f:
        f.seek(HEADER); payload=f.read()
    n=len(payload); sub=512
    flags=[]
    for s in range(0,n-sub,sub):
        ch=payload[s:s+sub]; m=len(ch)//2*2
        ee=entropy(ch[0:m:2]); oe=entropy(ch[1:m:2])
        msb=min(ee,oe); lsb=max(ee,oe)
        flags.append(2 if (msb<4 and lsb<4) else (1 if (msb<4 or lsb<4) else 0))
    runs=[]; i=0
    while i<len(flags):
        if flags[i]>=1:
            j=i
            while j<len(flags) and flags[j]>=1: j+=1
            runs.append((i*sub, j*sub)); i=j
        else: i+=1
    print(f"runs={len(runs)}")
    for k,(a,b) in enumerate(runs[:4]):
        seg=payload[a:b]
        # 仅打印可打印部分
        txt=''.join(chr(c) if 32<=c<127 else '.' for c in seg)
        print(f"\n--- run {k} [{a}..{b}] len={b-a} ---")
        print(txt[:2000])

if __name__=="__main__":
    main()
