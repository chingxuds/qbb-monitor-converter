#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定位 .media payload 中的低熵(疑似音频)连续区段, 提取并做基础统计 + 多方式解码试听前导。
不写最终文件, 仅打印诊断与导出原始字节供 ffmpeg 频谱检查。"""
import sys, os, math, struct
from collections import Counter

HEADER=24

def entropy(b):
    if not b: return 0.0
    cnt=[0]*256
    for x in b: cnt[x]+=1
    n=len(b); e=0.0
    for c in cnt:
        if c:
            p=c/n; e-=p*math.log2(p)
    return e

def main():
    path=sys.argv[1]
    with open(path,'rb') as f:
        f.seek(HEADER); payload=f.read()
    n=len(payload)
    blk=1024
    # 标记每个 512 字节窗口是否"纯低熵"(双低) 或 "混合"(单低)
    # 用更细的 512 窗口找边界
    sub=512
    flags=[]
    for s in range(0,n-sub,sub):
        ch=payload[s:s+sub]; m=len(ch)//2*2
        ee=entropy(ch[0:m:2]); oe=entropy(ch[1:m:2])
        msb=min(ee,oe); lsb=max(ee,oe)
        if msb<4.0 and lsb<4.0: flags.append(2)   # 纯音频
        elif msb<4.0 or lsb<4.0: flags.append(1)  # 混合
        else: flags.append(0)                      # 视频
    # 找连续纯音频段(标2)
    runs=[]
    i=0
    while i<len(flags):
        if flags[i]==2:
            j=i
            while j<len(flags) and flags[j]>=1:  # 含混合, 合并邻近
                j+=1
            runs.append((i*sub, j*sub))
            i=j
        else:
            i+=1
    print(f"payload={n} pure/mixed audio runs={len(runs)}")
    total_aud=sum(b-a for a,b in runs)
    print(f"total audio-ish bytes={total_aud} ({total_aud/n*100:.1f}%)")
    # 导出: 把"纯+混合"区段(>=1)拼接为 raw, 供多方式试解码
    out=bytearray()
    for a,b in runs:
        out+=payload[a:b]
    rawpath=path+".audraw"
    open(rawpath,'wb').write(out)
    print(f"wrote {rawpath} ({len(out)} bytes)")
    # 对第一段纯音频(>=1)做 int16 统计
    if runs:
        a,b=runs[0]
        seg=payload[a:b]
        # 以 s16le 解释
        vals=list(struct.unpack('<%dh'%(len(seg)//2), seg[:len(seg)//2*2]))
        if vals:
            mn=min(vals); mx=max(vals); mean=sum(vals)/len(vals)
            zc=sum(1 for k in range(1,len(vals)) if (vals[k-1]<0)!=(vals[k]<0))
            print(f"run0 len={b-a} s16le: min={mn} max={mx} mean={mean:.1f} zc={zc} ({zc/len(vals)*100:.1f}%)")
            print("  first 32 s16le:", vals[:32])
        # hex 前 48 字节
        print("  hex:", seg[:48].hex())

if __name__=="__main__":
    main()
