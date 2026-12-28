#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 type-39 SEI 的厂商自定义消息中提取疑似音频帧(非文本 + 高字节低熵),
按文件/NAL/消息顺序拼接, 多参数 PCM 判别并渲染 WAV。"""
import sys, os, math, subprocess
from collections import Counter
import numpy as np

HEADER = 24

def find_nal_units(data):
    out=[]; n=len(data); i=0; pos=[]
    while i<n-2:
        if data[i]==0 and data[i+1]==0 and data[i+2]==1: pos.append(i); i+=3
        elif i+3<n and data[i]==0 and data[i+1]==0 and data[i+2]==0 and data[i+3]==1: pos.append(i); i+=4
        else: i+=1
    for idx,p in enumerate(pos):
        sl=4 if data[p:p+4]==b'\x00\x00\x00\x01' else 3
        end=pos[idx+1] if idx+1<len(pos) else n
        payload=data[p+sl:end]
        if not payload: continue
        t=(payload[0]>>1)&0x3f
        out.append((t,payload))
    return out

def parse_sei_messages(payload):
    msgs=[]; i=1; L=len(payload)
    while i<L:
        ptype=0
        while i<L and payload[i]==0xFF: ptype+=255; i+=1
        if i>=L: break
        ptype+=payload[i]; i+=1
        psize=0
        while i<L and payload[i]==0xFF: psize+=255; i+=1
        if i>=L: break
        psize+=payload[i]; i+=1
        msg=payload[i:i+psize]; i+=psize
        msgs.append((ptype,psize,bytes(msg)))
        if psize<=0: break
    return msgs

def is_text(b):
    if not b: return False
    pr=sum(1 for x in b if 32<=x<127 or x in (9,10,13))
    return pr/len(b)>0.9

def ent(b):
    c=Counter(b); L=len(b); e=0
    for v in c.values():
        p=v/L; e-=p*math.log2(p)
    return e

def highbyte_entropy(b):
    """按 s16le 取高字节(偶数索引字节), 算熵。PCM近零时高字节集中在少数值, 熵低。"""
    if len(b)<4 or len(b)%2!=0: return 9.0
    hb=b[1::2]
    return ent(hb)

def score(sig):
    N=len(sig)
    if N<2000: return None
    win=160
    env=np.array([np.sqrt(np.mean(sig[i:i+win]**2)) for i in range(0,N-win,win)])
    cv=float(np.std(env)/(np.mean(env)+1e-9)) if len(env)>1 else 0
    zc=float(np.mean(np.abs(np.diff(np.sign(sig)))))
    dc=float(np.mean(np.abs(sig))); hp=float(np.mean(np.abs(np.diff(sig))))
    ac=np.correlate(sig-np.mean(sig),sig-np.mean(sig),mode='full')[len(sig)-1:][:400]
    best=0;bl=0
    for lag in range(53,201):
        if lag<len(ac) and ac[lag]>best: best=ac[lag];bl=lag
    ps=float(best/(ac[0] if ac[0]>0 else 1))
    return dict(rms=float(np.sqrt(np.mean(sig**2))),cv=cv,zc=zc,low_ratio=dc/(hp+1e-9),pitch_lag=bl,pitch_str=ps)

def to_sig(raw,width,signed,be):
    if width==1:
        a=np.frombuffer(raw,dtype=np.uint8).astype(np.float32)-128; a/=128
    else:
        need=width; usable=(len(raw)//need)*need
        if usable<need*8: return None
        dt=np.dtype(('>' if be else '<')+('i' if signed else 'u')+str(width))
        a=np.frombuffer(raw[:usable],dtype=dt).astype(np.float32)/(float(1<<(width*8-1)) if signed else float(1<<(width*8)))
    return a

def main():
    folder=sys.argv[1]
    files=sorted([os.path.join(folder,f) for f in os.listdir(folder) if f.endswith('.media')],
                 key=lambda x:int(os.path.basename(x)[:-6]))
    audio_frames=[]   # 疑似音频帧
    meta_binary=[]    # 其他非文本二进制(调试)
    for path in files:
        data=open(path,'rb').read()[HEADER:]
        for t,payload in find_nal_units(data):
            if t!=39: continue
            for ptype,psize,msg in parse_sei_messages(payload):
                if psize<40: continue
                if is_text(msg): continue
                nz=sum(1 for x in msg if x!=0xff and x!=0x00)
                if nz < psize*0.3:   # 主要是 ff/00 填充
                    continue
                he=highbyte_entropy(msg)
                if he < 3.5:   # 高字节低熵 = PCM 特征
                    audio_frames.append(msg)
                else:
                    meta_binary.append((ptype,psize,he))
    print(f"疑似音频帧(非文本+高字节低熵): {len(audio_frames)} 条, 字节={sum(len(x) for x in audio_frames)}")
    print(f"其他非文本二进制(debug): {len(meta_binary)} 条")
    if not audio_frames:
        print("NONE"); return
    raw=b''.join(audio_frames)
    rawpath=os.path.join(folder,"_sei_audio.raw"); open(rawpath,'wb').write(raw)
    ff=subprocess.check_output(["bash","-c","cd /Users/ching/Documents/Code/qbb-video-convert && source qbb_config.sh 2>/dev/null; echo $FFMPEG"]).decode().strip()
    # 直接从 known 路径
    ff="/Users/ching/.workbuddy/binaries/node/workspace/node_modules/ffmpeg-static/ffmpeg"
    combos=[("s16le 16k",16000,2,True,False),("s16be 16k",16000,2,True,True),
            ("s16le 8k",8000,2,True,False),("s16le 32k",32000,2,True,False),
            ("u8 16k",16000,1,False,False),("s16le 11k",11025,2,True,False)]
    best=None
    for name,rate,width,signed,be in combos:
        a=to_sig(raw,width,signed,be)
        if a is None: print(f"  {name}: 样本不足"); continue
        sc=score(a)
        print(f"  {name}: rms={sc['rms']:.4f} cv={sc['cv']:.3f} zc={sc['zc']:.3f} low_ratio={sc['low_ratio']:.2f} pitch_lag={sc['pitch_lag']} pitch_str={sc['pitch_str']:.3f}")
        if best is None or sc['pitch_str']>best[1]['pitch_str']:
            best=(name,sc,(rate,width,signed,be))
    # 渲染最佳
    name,sc,(rate,width,signed,be)=best
    a=to_sig(raw,width,signed,be)
    wav=os.path.join(folder,"_sei_audio.wav")
    tmp=os.path.join(folder,"_sei_audio_tmp.wav")
    subprocess.run([ff,"-y","-f",("s16le" if width==2 else "u8"),"-ar",str(rate),"-ac","1","-i",rawpath,"-c:a","pcm_s16le",tmp],capture_output=True)
    # 频谱
    for sc2 in ("log","lin"):
        png=os.path.join(folder,f"_sei_audio_{sc2}.png")
        subprocess.run([ff,"-y","-i",tmp,"-lavfi",f"showspectrum=s=1000x500:mode=combined:color=rainbow:scale={sc2}:fps=30","-frames:v","1",png],capture_output=True)
    subprocess.run([ff,"-y","-i",tmp,"-lavfi","showwaves=s=1000x200:mode=line","-frames:v","1",os.path.join(folder,"_sei_audio_wave.png")],capture_output=True)
    print(f"\n最佳解释: {name}  (pitch_str={sc['pitch_str']:.3f}) -> 已渲染 _sei_audio.wav / _sei_audio_*.png")

if __name__=="__main__":
    main()
