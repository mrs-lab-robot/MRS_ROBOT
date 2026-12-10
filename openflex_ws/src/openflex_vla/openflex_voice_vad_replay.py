#!/usr/bin/env python3
"""离线回放：把录制好的 raw 喂进 EnergyVAD，看它到底切不切出话音段。

用法：python3 openflex_voice_vad_replay.py <raw文件> [threshold_mult] [min_rms]
"""
import array
import math
import sys

SCRIPT_DIR = "/home/1024201092WYH/openflex_all/openflex_ws/src/openflex_vla"
sys.path.insert(0, SCRIPT_DIR)
from openflex_voice_receiver import EnergyVAD  # noqa: E402


def main():
    path = sys.argv[1]
    mult = float(sys.argv[2]) if len(sys.argv) > 2 else 2.5
    min_rms = float(sys.argv[3]) if len(sys.argv) > 3 else 80.0
    chunk = int(sys.argv[4]) if len(sys.argv) > 4 else 2048

    vad = EnergyVAD(rate=16000, start_frames=5, end_silence_sec=0.8,
                    min_sec=0.4, max_sec=15.0, threshold_mult=mult,
                    min_rms=min_rms, rearm_sec=0.8)

    raw = open(path, "rb").read()
    a = array.array("h")
    a.frombytes(raw[:len(raw) - (len(raw) % 2)])
    samples = a.tolist()

    n_utt = 0
    for i in range(0, len(samples), chunk):
        for utt in vad.process(samples[i:i + chunk]):
            n_utt += 1
            rms = math.sqrt(sum(s * s for s in utt) / len(utt))
            peak = max(map(abs, utt))
            t0 = i / 16000.0
            print(f"utt#{n_utt}: 起点~{t0:.1f}s 时长={len(utt)/16000:.2f}s "
                  f"rms={int(rms)} peak={peak}", flush=True)
    print(f"共切出 {n_utt} 段", flush=True)


if __name__ == "__main__":
    main()
