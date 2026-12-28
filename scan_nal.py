#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描 .media 剥头后 payload 中的所有 NAL 起始码, 统计各 NAL 类型的数量与字节数。
用于判断音频是否以特定 NAL 类型(如 SEI)嵌在 HEVC 流中。"""
import sys, os, re

HEADER=24
SC=re.compile(rb'\x00\x00\x00\x01|\x00\x00\x01')

NAMES={0:'TRAIL_N',1:'TRAIL_R',19:'IDR_W_RADL',20:'IDR_N_LP',21:'CRA',
       32:'VPS',33:'SPS',34:'PPS',35:'AUD',36:'EOS',37:'EOB',38:'FD',
       39:'SEI_PREFIX',40:'SEI_SUFFIX'}

def main():
    path=sys.argv[1]
    with open(path,'rb') as f:
        f.seek(HEADER); payload=f.read()
    n=len(payload)
    matches=list(SC.finditer(payload))
    print(f"file={os.path.basename(path)} payload={n} startcodes={len(matches)}")
    from collections import defaultdict
    cnt=defaultdict(int); byts=defaultdict(int)
    sizes=[]
    for i,m in enumerate(matches):
        p=m.start()
        sc_len=4 if payload[p:p+4]==b'\x00\x00\x00\x01' else 3
        hb=payload[p+sc_len] if p+sc_len<n else 0
        t=(hb>>1)&0x3f
        end=matches[i+1].start() if i+1<len(matches) else n
        size=end-(p+sc_len)
        cnt[t]+=1; byts[t]+=size; sizes.append((t,size))
    total_known=0
    print(f"{'type':>4} {'name':<12} {'count':>6} {'bytes':>10} {'MB':>7}")
    for t in sorted(cnt):
        name=NAMES.get(t,f'?{t}')
        mb=byts[t]/1048576
        print(f"{t:>4} {name:<12} {cnt[t]:>6} {byts[t]:>10} {mb:>7.3f}")
        total_known+=byts[t]
    print(f"sum of NAL payload bytes = {total_known} ({total_known/n*100:.1f}% of payload)")
    # 列出最大的 15 个非标准视频 NAL (排除 1/19/32/33/34/39)
    print("--- 最大的非视频标准 NAL (type not in 1/19/32/33/34/39) ---")
    others=[(t,s,p) for (t,s),p in zip(sizes,matches)]  # approximate
    big=[(t,s) for t,s in sizes if t not in (1,19,32,33,34,39)]
    big.sort(key=lambda x:-x[1])
    for t,s in big[:15]:
        print(f"  type={t} size={s}")

if __name__=="__main__":
    main()
