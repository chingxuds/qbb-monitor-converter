#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从会话文件夹的全部 .media 文件中, 提取"非标准/非视频/非文本SEI"的 NAL 单元载荷,
拼接为裸音频候选, 并用 ffmpeg 渲染成 WAV + 频谱图(PNG)供人工判读。

用法:
  python3 extract_audio_nal.py <session_folder> [--types EXCLUDE]
默认排除: 标准视频类型 1/19/32/33/34 与 文本/填充 SEI(39)。
可选 --include0 把 type0(TRAIL_N) 也并入。
"""
import sys, os, re, subprocess, argparse

HEADER=24
SC=re.compile(rb'\x00\x00\x00\x01|\x00\x00\x01')
VIDEO_TYPES={1,19,32,33,34}
SEI_TYPES={39}

def ffmpeg():
    import qbb_config as c
    return c.CFG['codec']['ffmpeg']

def parse_nals(payload):
    matches=list(SC.finditer(payload))
    n=len(payload)
    out=[]
    for i,m in enumerate(matches):
        p=m.start()
        sc_len=4 if payload[p:p+4]==b'\x00\x00\x00\x01' else 3
        hb=payload[p+sc_len] if p+sc_len<n else 0
        t=(hb>>1)&0x3f
        end=matches[i+1].start() if i+1<len(matches) else n
        out.append((t, payload[p+sc_len:end]))
    return out

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--include0", action="store_true", help="把 type0 也并入音频候选")
    ap.add_argument("--only", type=str, default="", help="只取这些 type(逗号), 覆盖默认排除")
    args=ap.parse_args()
    folder=args.folder
    media=sorted([os.path.join(folder,f) for f in os.listdir(folder) if f.endswith(".media")],
                 key=lambda x:int(os.path.basename(x)[:-6]))
    exclude=set(VIDEO_TYPES)|set(SEI_TYPES)
    if not args.include0: exclude.add(0)
    if args.only:
        only=set(int(x) for x in args.only.split(","))
    else:
        only=None
    raw=bytearray()
    per_type={}
    for path in media:
        with open(path,'rb') as f:
            f.seek(HEADER); payload=f.read()
        for t,data in parse_nals(payload):
            if only is not None:
                if t not in only: continue
            else:
                if t in exclude: continue
            raw+=data
            per_type[t]=per_type.get(t,0)+len(data)
    print("per-type bytes:", dict(sorted(per_type.items())))
    print("total raw bytes:", len(raw))
    if not raw:
        print("NO DATA"); return
    tag="inc0" if args.include0 else "exc0"
    if args.only: tag="only"+args.only.replace(",","_")
    rawpath=os.path.join(folder, f"_extract_{tag}.raw")
    open(rawpath,'wb').write(raw)
    ff=ffmpeg()
    # 多种解读: s16le / s16be / u8, 各渲染频谱图
    for fmt,label in [("s16le","s16le"),("s16be","s16be"),("u8","u8")]:
        wav=os.path.join(folder, f"_extract_{tag}_{label}.wav")
        png=os.path.join(folder, f"_spec_{tag}_{label}.png")
        cmd=[ff,"-y","-f",fmt,"-ar","16000","-ac","1","-i",rawpath,
             "-c:a","pcm_s16le",wav]
        subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        # 频谱图
        cmd2=[ff,"-y","-i",wav,"-lavfi","showspectrum=mode=combined:color=rainbow:scale=log:s=900x300",
              "-frames:v","1",png]
        r=subprocess.run(cmd2, capture_output=True, text=True, timeout=120)
        print(f"{label}: wav={os.path.getsize(wav) if os.path.exists(wav) else 0} png={png} ok={r.returncode==0}")
    print("raw written:", rawpath)

if __name__=="__main__":
    main()
