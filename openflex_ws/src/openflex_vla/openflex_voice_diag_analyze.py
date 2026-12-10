#!/usr/bin/env python3
"""诊断分析：对 /tmp/diag/*.raw 计算 RMS 统计与每秒 RMS 曲线。

只做电平分析（快），用来判断用户声音进了哪个源、在录音的哪个时段。
"""
import array
import glob
import os
import sys

RATE = 16000


def rms_stats(samples):
    if not samples:
        return 0.0, 0.0
    n = len(samples)
    mean = sum(samples) / n
    var = sum((s - mean) ** 2 for s in samples) / n
    return var ** 0.5, max(abs(s) for s in samples)


def main():
    for raw in sorted(glob.glob("/tmp/diag/*.raw")):
        name = os.path.basename(raw)[:-4]
        with open(raw, "rb") as f:
            data = f.read()
        arr = array.array("h")
        arr.frombytes(data[:len(data) - (len(data) % 2)])
        samples = arr.tolist()
        total_rms, peak = rms_stats(samples)
        per_sec = []
        for i in range(0, len(samples), RATE):
            seg = samples[i:i + RATE]
            if not seg:
                break
            r, _ = rms_stats(seg)
            per_sec.append(int(r))
        print(f"{name}: 时长={len(samples)/RATE:.0f}s 平均RMS={int(total_rms)} "
              f"峰值={peak}", flush=True)
        # 每秒 RMS，一行 10 个，方便看语音尖峰
        for i in range(0, len(per_sec), 10):
            chunk = per_sec[i:i + 10]
            print(f"   {i:2d}s..{i+len(chunk):2d}s: " + " ".join(
                f"{v:6d}" for v in chunk), flush=True)


if __name__ == "__main__":
    main()
