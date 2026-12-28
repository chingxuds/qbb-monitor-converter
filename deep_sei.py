#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""严格解析 type-39 SEI NAL 内的每条 SEI 消息, 找非文本/大体积载荷(可能藏 codec101 音频)。"""
import sys, os
from collections import Counter

HEADER = 24
SC = b'\x00\x00\x00\x01'

def find_nal_units(data):
    """naive 起始码切分, 返回 [(type, payload), ...] (不处理 EPB, 仅用于找 SEI)。"""
    out = []
    n = len(data); i = 0; pos = []
    while i < n-2:
        if data[i]==0 and data[i+1]==0 and data[i+2]==1:
            pos.append(i); i += 3
        elif i+3<n and data[i]==0 and data[i+1]==0 and data[i+2]==0 and data[i+3]==1:
            pos.append(i); i += 4
        else:
            i += 1
    for idx,p in enumerate(pos):
        sl = 4 if data[p:p+4]==b'\x00\x00\x00\x01' else 3
        end = pos[idx+1] if idx+1<len(pos) else n
        payload = data[p+sl:end]
        if not payload: continue
        t = (payload[0]>>1)&0x3f
        out.append((t, payload))
    return out

def parse_sei_messages(payload):
    """payload 去掉 NAL 头字节后, 按长度解析 SEI 消息。返回 [(ptype, psize, msgbytes), ...]"""
    msgs = []
    i = 1  # 跳过 NAL header 字节
    L = len(payload)
    while i < L:
        # 去掉 rbsp 对齐/stop bit 前的尾部(简单处理: 若剩余很短则停)
        ptype = 0
        while i < L and payload[i]==0xFF:
            ptype += 255; i += 1
        if i >= L: break
        ptype += payload[i]; i += 1
        psize = 0
        while i < L and payload[i]==0xFF:
            psize += 255; i += 1
        if i >= L: break
        psize += payload[i]; i += 1
        msg = payload[i:i+psize]
        i += psize
        msgs.append((ptype, psize, bytes(msg)))
        if psize <= 0:  # 防止死循环
            break
    return msgs

def is_text(b):
    if not b: return False
    printable = sum(1 for x in b if 32<=x<127 or x in (9,10,13))
    return printable/len(b) > 0.9

def ent(b):
    from collections import Counter as C
    c = C(b); L=len(b); e=0
    for v in c.values():
        p=v/L; e-=p*(p.bit_length() and __import__('math').log2(p))
    return e

def main():
    folder = sys.argv[1]
    files = sorted([os.path.join(folder,f) for f in os.listdir(folder) if f.endswith('.media')],
                   key=lambda x:int(os.path.basename(x)[:-6]))
    type_counter = Counter()
    sei_ptype_counter = Counter()
    big_nontext = []
    total_sei_msgs = 0
    for path in files:
        data = open(path,'rb').read()[HEADER:]
        nals = find_nal_units(data)
        for t,payload in nals:
            type_counter[t]+=1
            if t==39:
                msgs = parse_sei_messages(payload)
                for ptype,psize,msg in msgs:
                    total_sei_msgs += 1
                    sei_ptype_counter[ptype]+=1
                    if psize > 200 and not is_text(msg):
                        # 检查是否几乎全 ff 填充
                        nz = sum(1 for x in msg if x!=0xff and x!=0x00)
                        if nz > 50:  # 非填充
                            big_nontext.append((os.path.basename(path),ptype,psize,nz,msg[:32].hex()))
    print("=== 文件级 NAL 类型计数(前若干) ===")
    for t in sorted(type_counter)[:12]:
        print(f"  type {t}: {type_counter[t]}")
    print(f"\n=== SEI 消息总数: {total_sei_msgs} ===")
    print("=== SEI payloadType 计数 ===")
    for pt in sorted(sei_ptype_counter):
        print(f"  ptype {pt}: {sei_ptype_counter[pt]}")
    print(f"\n=== 大体积(>200B) 非文本 且 非 ff填充 的 SEI 载荷: {len(big_nontext)} 条 ===")
    for fn,pt,ps,nz,h in big_nontext[:30]:
        print(f"  {fn} ptype={pt} size={ps} nonff_bytes={nz} head={h}")
    if not big_nontext:
        print("  (无 — SEI 中没有藏音频迹象, 全是文本/ff填充)")

if __name__=="__main__":
    main()
