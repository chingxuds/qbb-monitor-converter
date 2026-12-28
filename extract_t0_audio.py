#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""提取 type-0 自定义 NAL 中的"疑似音频"数据: 只取 size>阈值 且 熵较低 的单元,
可选去除每个单元首字节(疑似帧头), 按文件顺序拼接, 输出 raw 并渲染频谱/波形。"""
import sys, os, re, subprocess, argparse, math
from collections import Counter

HEADER=24
SC=re.compile(rb'\x00\x00\x00\x01|\x00\x00\x01')

def ent(b):
    c=Counter(b); L=len(b); e=0
    for v in c.values():
        p=v/L; e-=p*math.log2(p)
    return e

def ffmpeg():
    import qbb_config as c
    return c.CFG['codec']['ffmpeg']

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--minsize", type=int, default=100)
    ap.add_argument("--maxent", type=float, default=6.5)
    ap.add_argument("--strip", type=int, default=1, help="每单元去首字节数(疑似帧头)")
    ap.add_argument("--rate", type=int, default=16000)
    args=ap.parse_args()
    folder=args.folder
    media=sorted([os.path.join(folder,f) for f in os.listdir(folder) if f.endswith('.media')],
                 key=lambda x:int(os.path.basename(x)[:-6]))
    raw=bytearray()
    cnt=0; tot=0
    for path in media:
        data=open(path,'rb').read()[HEADER:]
        n=len(data); ms=list(SC.finditer(data))
        for i,m in enumerate(ms):
            p=m.start(); sl=4 if data[p:p+4]==b'\x00\x00\x00\x01' else 3
            hb=data[p+sl] if p+sl<n else 0; t=(hb>>1)&0x3f
            e=ms[i+1].start() if i+1<len(ms) else n
            d=data[p+sl:e]
            if t==0 and len(d)>args.minsize and ent(d)<args.maxent:
                raw+=d[args.strip:]; cnt+=1; tot+=len(d)
    print(f"type0 units kept={cnt} bytes={tot} extracted={len(raw)}")
    if not raw:
        print("NONE"); return
    rawpath=os.path.join(folder,"_t0audio.raw"); open(rawpath,'wb').write(raw)
    ff=ffmpeg()
    wav=os.path.join(folder,"_t0audio.wav")
    subprocess.run([ff,"-y","-f","s16le","-ar",str(args.rate),"-ac","1","-i",rawpath,
                    "-c:a","pcm_s16le",wav],capture_output=True)
    for sc in ("log","lin"):
        png=os.path.join(folder,f"_t0audio_{sc}.png")
        subprocess.run([ff,"-y","-i",wav,
            "-lavfi",f"showspectrum=s=1000x500:mode=combined:color=rainbow:scale={sc}:fps=30",
            "-frames:v","1",png],capture_output=True)
    # 波形
    subprocess.run([ff,"-y","-i",wav,"-lavfi","showwaves=s=1000x200:mode=line","-frames:v","1",
                   os.path.join(folder,"_t0audio_wave.png")],capture_output=True)
    print("rendered:", rawpath)

if __name__=="__main__":
    main()
