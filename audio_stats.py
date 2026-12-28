#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对 .media 中"非视频标准"NAL 载荷做音频统计, 判断它们是否真含音频(而不是视频数据/填充)。
按多种解读(s16le/s16be/u8)计算 RMS、过零率、取值范围, 并统计熵。"""
import sys, os, re, math, struct
from collections import Counter

HEADER=24
SC=re.compile(rb'\x00\x00\x00\x01|\x00\x00\x01')
VIDEO={1,19,32,33,34}; SEI={39}

def parse(path):
    data=open(path,'rb').read()[HEADER:]
    ms=list(SC.finditer(data)); n=len(data); out=[]
    for i,m in enumerate(ms):
        p=m.start(); sl=4 if data[p:p+4]==b'\x00\x00\x00\x01' else 3
        hb=data[p+sl] if p+sl<n else 0; t=(hb>>1)&0x3f
        e=ms[i+1].start() if i+1<len(ms) else n
        out.append((t, data[p+sl:e]))
    return out

def stats(buf, fmt):
    if fmt=='s16le':
        v=struct.unpack('<'+'h'*(len(buf)//2), buf[:len(buf)//2*2])
    elif fmt=='s16be':
        v=struct.unpack('>'+'h'*(len(buf)//2), buf[:len(buf)//2*2])
    else: # u8
        v=struct.unpack('B'*(len(buf)//1), buf)
        v=[x-128 for x in v]
    if not v: return None
    rms=math.sqrt(sum(x*x for x in v)/len(v))
    zc=sum(1 for k in range(1,len(v)) if (v[k-1]<0)!=(v[k]<0))
    return len(v), min(v), max(v), rms, zc/len(v)

def ent(b):
    c=Counter(b); L=len(b); e=0
    for val in c.values():
        p=val/L; e-=p*math.log2(p)
    return e

def analyze(folder, label, types):
    media=sorted([os.path.join(folder,f) for f in os.listdir(folder) if f.endswith('.media')],
                key=lambda x:int(os.path.basename(x)[:-6]))
    raw=bytearray(); bytetype=Counter()
    for path in media:
        for t,d in parse(path):
            if t in types:
                raw+=d; bytetype[t]+=len(d)
    if not raw:
        print(f"[{label}] NO DATA"); return
    print(f"[{label}] total={len(raw)} bytes  per-type-top={bytetype.most_common(6)}")
    print(f"   entropy={ent(bytes(raw)):.3f}")
    for fmt in ('s16le','s16be','u8'):
        s=stats(bytes(raw),fmt)
        if s: print(f"   {fmt}: n={s[0]} min={s[1]} max={s[2]} rms={s[3]:.1f} zc={s[4]*100:.1f}%")
    # 写 raw 供 ffmpeg 试渲染
    open(os.path.join(folder,f"_aud_{label}.raw"),'wb').write(raw)

if __name__=="__main__":
    folder=sys.argv[1]
    analyze(folder, "custom(no0,noSEI)", set(range(64))-(VIDEO|SEI|{0}))
    analyze(folder, "type0+audio_candidates", {0}|(set(range(64))-(VIDEO|SEI|{0})))
    analyze(folder, "type0only", {0})
