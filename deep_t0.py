#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""严格(带 EPB 处理)解析 .media 的 HEVC Annex-B, 针对 type-0 NAL 做多参数 PCM 语音判别。"""
import sys, os, struct, math
import numpy as np

HEADER = 24

def find_start_codes(data):
    """返回所有起始码位置(真正 00 00 01 / 00 00 00 01), 考虑 EPB。"""
    # 先移除 EPB: 00 00 03 -> 00 00 (仅当 03 后跟 00/01/02/03)
    out = bytearray()
    i = 0; n = len(data)
    while i < n:
        if i+2 < n and data[i]==0 and data[i+1]==0 and data[i+2]==3 and i+3<n and data[i+3]<=3:
            out.append(0); out.append(0); i += 3   # 跳过 03
        else:
            out.append(data[i]); i += 1
    # 现在在 out 中找 00 00 01 / 00 00 00 01
    pos = []
    m = len(out)
    i = 0
    while i < m-2:
        if out[i]==0 and out[i+1]==0 and out[i+2]==1:
            pos.append(i); i += 3
        elif i+3<m and out[i]==0 and out[i+1]==0 and out[i+2]==0 and out[i+3]==1:
            pos.append(i); i += 4
        else:
            i += 1
    return bytes(out), pos

def parse_nals(clean):
    """clean = EPB 已移除的流; 返回 [(type, payload_bytes), ...]"""
    nals = []
    # 找起始码(clean 里已无 EPB, 但可能有 4 字节 00 00 00 01)
    pos = []
    m = len(clean); i = 0
    while i < m-2:
        if clean[i]==0 and clean[i+1]==0 and clean[i+2]==1:
            pos.append(i); i += 3
        elif i+3<m and clean[i]==0 and clean[i+1]==0 and clean[i+2]==0 and clean[i+3]==1:
            pos.append(i); i += 4
        else:
            i += 1
    for idx, p in enumerate(pos):
        sl = 4 if clean[p:p+4]==b'\x00\x00\x00\x01' else 3
        end = pos[idx+1] if idx+1 < len(pos) else m
        payload = clean[p+sl:end]
        if not payload:
            continue
        t = (payload[0] >> 1) & 0x3f
        nals.append((t, payload))
    return nals

def speech_score(samples):
    """输入 float32 数组(已归一化). 返回多项语音相似度指标。"""
    N = len(samples)
    if N < 256:
        return None
    # 1) 能量包络调制: 10ms 窗(假设 16k)RMS, 看变异系数
    win = 160
    env = []
    for s in range(0, N-win, win):
        seg = samples[s:s+win]
        env.append(np.sqrt(np.mean(seg**2)))
    env = np.array(env)
    cv = float(np.std(env)/(np.mean(env)+1e-9)) if len(env)>1 else 0.0
    # 2) 过零率(归一化到每样本)
    zc = float(np.mean(np.abs(np.diff(np.sign(samples)))))  # ~2*P(zc per sample)
    # 3) 低频能量占比: 用一阶差分近似高通, 看原能量中低频(直流趋势)占比
    dc = float(np.mean(np.abs(samples)))          # 含低频
    hp = float(np.mean(np.abs(np.diff(samples)))) # 高通后能量
    low_ratio = dc/(hp+1e-9)
    # 4) 有调性/谐波: 自相关在 pitch 区间(80-300Hz@16k -> lag 53..200)找峰
    # 取一段稳定能量段
    if len(env) > 0:
        seg_start = int(np.argmax(env)) if np.max(env)>0 else 0
    else:
        seg_start = 0
    seg = samples[seg_start*win: seg_start*win+8000]
    if len(seg) < 2000:
        seg = samples[:min(N,8000)]
    # 自相关
    ac = np.correlate(seg-np.mean(seg), seg-np.mean(seg), mode='full')[len(seg)-1:]
    ac = ac[:400]
    best_lag = 0; best_v = 0
    for lag in range(53, 201):
        if lag < len(ac) and ac[lag] > best_v:
            best_v = ac[lag]; best_lag = lag
    norm = ac[0] if ac[0]>0 else 1
    pitch_strength = float(best_v/norm)
    return dict(cv=cv, zc=zc, low_ratio=low_ratio, pitch_lag=best_lag, pitch_strength=pitch_strength)

def try_pcm(rawbytes, rate, width, signed, big_endian):
    """把 rawbytes 当 PCM 解析成 float32。返回 None 若长度不够。"""
    n = len(rawbytes)
    if width==1:
        a = np.frombuffer(rawbytes, dtype=np.uint8).astype(np.float32)
        if signed:
            a = a - 128.0
        else:
            a = a - 128.0
        a = a/128.0
    else:
        fmt = (('>' if big_endian else '<') + ('i' if signed else 'u') + str(width))
        need = width
        # 截断到偶数个样本
        usable = (n//need)*need
        if usable < need*4:
            return None
        arr = np.frombuffer(rawbytes[:usable], dtype=np.dtype(fmt))
        a = arr.astype(np.float32)/ (float(1<<(width*8-1)) if signed else float(1<<(width*8)))
    return a

def main():
    folder = sys.argv[1]
    files = sorted([os.path.join(folder,f) for f in os.listdir(folder) if f.endswith('.media')],
                   key=lambda x:int(os.path.basename(x)[:-6]))
    all_nals = []
    for path in files:
        data = open(path,'rb').read()
        body = data[HEADER:]
        clean, _ = find_start_codes(body)
        nals = parse_nals(clean)
        all_nals.extend(nals)
    # 类型直方图
    from collections import Counter
    hist = Counter(t for t,_ in all_nals)
    print("=== NAL 类型直方图(EPB 修正) ===")
    for t in sorted(hist):
        print(f"  type {t:2d}: {hist[t]} 个")
    t0 = [p for t,p in all_nals if t==0]
    print(f"\n=== type-0 NAL 统计 ===")
    print(f"  数量: {len(t0)}")
    sizes = np.array([len(p) for p in t0])
    print(f"  尺寸 min/median/max: {sizes.min()}/{int(np.median(sizes))}/{sizes.max()}")
    # 首字节分布
    firsts = Counter(p[0] for p in t0 if p)
    print(f"  首字节(mode 5): {firsts.most_common(5)}")
    # 尺寸-1 是否一致(暗示 1 字节帧头+定长载荷)
    szm1 = Counter((len(p)-1) for p in t0 if len(p)>1)
    print(f"  (size-1) 最常见值 top5: {szm1.most_common(5)}")

    # 拼接 type-0 载荷
    raw = b''.join(t0)
    print(f"\n=== type-0 拼接原始字节: {len(raw)} ===")

    # 多参数判别: 在 16k 假设下, 试不同 strip / width / endian
    # 但 strip 会改变边界, 这里对整段拼接做整体判别更稳
    print("\n=== 多解释判别 (speech_score) ===")
    combos = [
        ("s16le 16k strip0", 16000, 2, True, False, 0),
        ("s16le 16k strip1", 16000, 2, True, False, 1),
        ("s16be 16k strip0", 16000, 2, True, True, 0),
        ("s16be 16k strip1", 16000, 2, True, True, 1),
        ("s16le 8k  strip1", 8000,  2, True, False, 1),
        ("s16le 32k strip1", 32000, 2, True, False, 1),
        ("u8    16k strip1", 16000, 1, False, False, 1),
    ]
    for name, rate, width, signed, be, strip in combos:
        sub = raw[strip:]
        a = try_pcm(sub, rate, width, signed, be)
        if a is None:
            print(f"  {name}: 样本不足, 跳过"); continue
        sc = speech_score(a)
        print(f"  {name}: cv={sc['cv']:.3f} zc={sc['zc']:.3f} low_ratio={sc['low_ratio']:.2f} "
              f"pitch_lag={sc['pitch_lag']} pitch_str={sc['pitch_strength']:.3f}")

    # 参考: 纯白噪声的指标
    rng = np.random.default_rng(0)
    wn = rng.standard_normal(80000).astype(np.float32)
    scw = speech_score(wn)
    print(f"\n[参考] 白噪声: cv={scw['cv']:.3f} zc={scw['zc']:.3f} low_ratio={scw['low_ratio']:.2f} "
          f"pitch_str={scw['pitch_strength']:.3f}")
    # 参考: 合成语音-like(AM 调制噪声)
    t = np.arange(80000)/16000.0
    synth = (0.5+0.5*np.sin(2*np.pi*4*t)) * np.sin(2*np.pi*200*t) * 0.3
    scs = speech_score(synth.astype(np.float32))
    print(f"[参考] 合成语音样: cv={scs['cv']:.3f} zc={scs['zc']:.3f} low_ratio={scs['low_ratio']:.2f} "
          f"pitch_str={scs['pitch_strength']:.3f}")

if __name__=="__main__":
    main()
