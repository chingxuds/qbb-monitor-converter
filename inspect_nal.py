#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对每个 NAL 单元: 报告类型、大小、前 64 字节 hex + 可打印 ASCII 预览。
重点找出: (1) 含可读文本(疑似元数据)的 NAL; (2) 可能是音频二进制的 NAL。"""
import sys, os, re

HEADER=24
SC=re.compile(rb'\x00\x00\x00\x01|\x00\x00\x01')

def printable(b):
    return ''.join(chr(c) if 32<=c<127 else '.' for c in b)

def main():
    path=sys.argv[1]
    with open(path,'rb') as f:
        f.seek(HEADER); payload=f.read()
    n=len(payload)
    matches=list(SC.finditer(payload))
    print(f"file={os.path.basename(path)} payload={n} nals={len(matches)}")
    from collections import defaultdict
    seen=defaultdict(int)
    for i,m in enumerate(matches):
        p=m.start()
        sc_len=4 if payload[p:p+4]==b'\x00\x00\x00\x01' else 3
        hb=payload[p+sc_len] if p+sc_len<n else 0
        t=(hb>>1)&0x3f
        end=matches[i+1].start() if i+1<len(matches) else n
        size=end-(p+sc_len)
        seen[t]+=1
        if seen[t]<=2 or t in (39,0):  # 看前两个 + SEI + TRAIL_N
            seg=payload[p+sc_len:p+sc_len+min(size,64)]
            print(f"@{p:7d} type={t:2d} size={size:6d} hex={seg[:32].hex()} ascii={printable(seg[:48])}")
    # 定位文本区域: 找 ",<digits>" 模式
    txt=re.findall(rb',\d{2,3}', payload)
    print(f"\n文本数字片段(,NNN) 命中={len(txt)} 样例={[x.decode() for x in txt[:10]]}")

if __name__=="__main__":
    main()
