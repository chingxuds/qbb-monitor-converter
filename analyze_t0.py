#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""深入分析 type-0(TRAIL_N) 自定义 NAL: 大小分布、逐单元熵、内部结构,
判断它是独立音频流(周期性/规律)还是视频数据(随机)。"""
import sys, os, re, math, struct
from collections import Counter

HEADER=24
SC=re.compile(rb'\x00\x00\x00\x01|\x00\x00\x01')

def ent(b):
    c=Counter(b); L=len(b); e=0
    for v in c.values():
        p=v/L; e-=p*math.log2(p)
    return e

def main():
    path=sys.argv[1]
    data=open(path,'rb').read()[HEADER:]
    n=len(data)
    ms=list(SC.finditer(data))
    t0=[]
    for i,m in enumerate(ms):
        p=m.start(); sl=4 if data[p:p+4]==b'\x00\x00\x00\x01' else 3
        hb=data[p+sl] if p+sl<n else 0; t=(hb>>1)&0x3f
        e=ms[i+1].start() if i+1<len(ms) else n
        if t==0:
            t0.append((p, data[p+sl:e]))
    print(f"file={os.path.basename(path)} type0_count={len(t0)} total_bytes={sum(len(d) for _,d in t0)}")
    sizes=sorted(len(d) for _,d in t0)
    print(f"size: min={sizes[0]} max={sizes[-1]} median={sizes[len(sizes)//2]}")
    # 逐单元熵分布
    ents=[ent(d) for _,d in t0]
    print(f"per-NAL entropy: min={min(ents):.2f} max={max(ents):.2f} mean={sum(ents)/len(ents):.2f}")
    lo=[e for e in ents if e<5.0]; mid=[e for e in ents if 5.0<=e<7.0]; hi=[e for e in ents if e>=7.0]
    print(f"  entropy<5.0: {len(lo)} units  5-7: {len(mid)}  >=7: {len(hi)}")
    # 看最小的几个 type0 NAL(可能最像音频)
    t0_sorted=sorted(t0, key=lambda x: len(x[1]))
    print("\n--- 最小的 5 个 type0 NAL ---")
    for off,d in t0_sorted[:5]:
        print(f"@ {off} size={len(d)} ent={ent(d):.2f} hex={d[:48].hex()}")
    print("\n--- 最大的 3 个 type0 NAL ---")
    for off,d in sorted(t0, key=lambda x:-len(x[1]))[:3]:
        print(f"@ {off} size={len(d)} ent={ent(d):.2f} hex={d[:48].hex()}")
    # 把所有 type0 中 熵<5 的单元拼接, 渲染频谱
    low_raw=bytearray()
    for _,d in t0:
        if ent(d)<5.0: low_raw+=d
    print(f"\nlow-entropy(<5) type0 bytes={len(low_raw)}")
    if low_raw:
        out=os.path.join(os.path.dirname(path),"_t0_lowent.raw")
        open(out,'wb').write(low_raw)
        print("wrote", out)
    # 全 type0 raw 也写(供外部测不同采样率)
    open(os.path.join(os.path.dirname(path),"_t0_all.raw"),'wb').write(b''.join(d for _,d in t0))

if __name__=="__main__":
    main()
