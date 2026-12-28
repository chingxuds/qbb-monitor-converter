#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""结构无关的音频探测: 把全部 .media body 拼接, 在 4 种 PCM 解释下做滑动窗 FFT 自相关,
找是否存在具备基频周期性的音频(真语音 pitch_str 高, 噪声低)。"""
import sys, os
import numpy as np

HEADER = 24

def load_body(folder):
    files=sorted([os.path.join(folder,f) for f in os.listdir(folder) if f.endswith('.media')],
                 key=lambda x:int(os.path.basename(x)[:-6]))
    chunks=[]
    for p in files:
        d=open(p,'rb').read()[HEADER:]
        chunks.append(np.frombuffer(d,dtype=np.uint8))
    return np.concatenate(chunks)

def to_float(body, width, signed, be):
    if width==1:
        a=body.astype(np.float32)-128.0; a/=128.0; return a
    need=width; usable=(len(body)//need)*need
    if usable<need*100: return None
    dt=np.dtype(('>' if be else '<')+('i' if signed else 'u')+str(width))
    a=np.frombuffer(body[:usable].tobytes(),dtype=dt).astype(np.float32)
    a/=(float(1<<(width*8-1)) if signed else float(1<<(width*8)))
    return a

def window_scan(a, sr, win_s=2.0, step_s=1.0):
    win=int(win_s*sr); step=int(step_s*sr); N=len(a)
    lags=range(53,201)  # 80-300Hz @16k
    best={'ps':-1}
    results=[]
    i=0; cnt=0
    while i+win<=N:
        w=a[i:i+win]; w=w-np.mean(w)
        W=np.fft.rfft(w)
        ac=np.fft.irfft(W*np.conj(W))[:400]   # 循环自相关(取实部)
        ac=ac.real
        if ac[0]<=1e-9:
            i+=step; cnt+=1; continue
        bl=53; bv=ac[53]
        for lag in lags:
            if ac[lag]>bv: bv=ac[lag]; bl=lag
        ps=float(bv/ac[0])
        # 低频占比
        dc=float(np.mean(np.abs(w))); hp=float(np.mean(np.abs(np.diff(w))))
        lr=dc/(hp+1e-9)
        zc=float(np.mean(np.abs(np.diff(np.sign(w)))))
        t0=i/sr
        results.append((t0,ps,lr,zc))
        if ps>best['ps']:
            best={'ps':ps,'lr':lr,'zc':zc,'t':t0,'bl':bl}
        i+=step; cnt+=1
    return best, results

def main():
    folder=sys.argv[1]
    body=load_body(folder)
    print(f"body 总字节: {len(body)} ({len(body)/16000/60:.1f} 分钟 @16k)")
    combos=[("s16le 16k",16000,2,True,False),("s16be 16k",16000,2,True,True),
            ("s16le 8k",8000,2,True,False),("s16le 32k",32000,2,True,False),
            ("u8 16k",16000,1,False,False)]
    overall_best=None
    for name,sr,width,signed,be in combos:
        a=to_float(body,width,signed,be)
        if a is None:
            print(f"  {name}: 样本不足"); continue
        best,results=window_scan(a,sr)
        # 统计有多少窗 pitch_str 高于阈值(连续性)
        hot=sum(1 for r in results if r[1]>0.4)
        print(f"  {name}: 最佳窗 t={best['t']:.1f}s pitch_str={best['ps']:.3f} low_ratio={best['lr']:.2f} zc={best['zc']:.3f} | pitch>0.4 的窗数={hot}/{len(results)}")
        if overall_best is None or best['ps']>overall_best['ps']:
            overall_best={'name':name,**best}
    print(f"\n>>> 全局最佳解释: {overall_best['name']} pitch_str={overall_best['ps']:.3f} @ t={overall_best['t']:.1f}s")
    print(">>> 判读: 真语音 pitch_str 通常 >0.5 且 hot 窗连续成片; 噪声 pitch_str<0.1 且 hot=0")

if __name__=="__main__":
    main()
