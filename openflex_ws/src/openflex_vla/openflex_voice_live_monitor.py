#!/usr/bin/env python3
"""实时电平监视器：用和 MicReceiver 完全一样的方式 parec 采 USB 麦克风，
每秒打印 RMS/峰值/门限，并打印 VAD 触发。跑 30 秒，用来现场定位「识别不到」。

用法：python3 openflex_voice_live_monitor.py [秒数]
"""
import array
import math
import subprocess
import sys
import time

SCRIPT_DIR = "/home/1024201092WYH/openflex_all/openflex_ws/src/openflex_vla"
sys.path.insert(0, SCRIPT_DIR)
from openflex_voice_receiver import EnergyVAD  # noqa: E402

SRC = ("alsa_input.usb-DE475C4A_P050303_SN0002_2K_USB_Camera_"
       "DE475C4A_P050303_SN0002-02.mono-fallback")


def main():
    secs = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    vad = EnergyVAD(rate=16000, start_frames=5, end_silence_sec=0.8,
                    min_sec=0.4, max_sec=15.0, threshold_mult=2.5,
                    min_rms=80.0, rearm_sec=0.8)
    proc = subprocess.Popen(
        ["parec", "--format=s16le", "--rate=16000", "--channels=1",
         "--device", SRC], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    print(f"[监视] parec pid={proc.pid}，录制 {secs}s，请现在说「你好」", flush=True)
    buf = b""
    sec_samples = []
    start = time.time()
    last_sec = -1
    n_utt = 0
    while time.time() - start < secs:
        try:
            chunk = proc.stdout.read1(4096)
        except OSError:
            chunk = b""
        if not chunk:
            time.sleep(0.02)
            continue
        buf += chunk
        n = len(buf) - (len(buf) % 2)
        if n < 2:
            continue
        a = array.array("h")
        a.frombytes(buf[:n])
        buf = buf[n:]
        s = a.tolist()
        sec_samples.extend(s)
        sec = int(time.time() - start)
        if sec != last_sec:
            if sec_samples:
                rms = math.sqrt(sum(x * x for x in sec_samples) / len(sec_samples))
                pk = max(map(abs, sec_samples))
                print(f"[{last_sec + 1:2d}s] rms={int(rms)} peak={pk} "
                      f"门限={int(vad.threshold)} 噪声底={int(vad.noise_floor or 0)}",
                      flush=True)
            sec_samples = []
            last_sec = sec
        for utt in vad.process(s):
            n_utt += 1
            print(f"[VAD] 触发#{n_utt} 时长={len(utt) / 16000:.2f}s "
                  f"rms={int(math.sqrt(sum(x * x for x in utt) / len(utt)))}",
                  flush=True)
    proc.terminate()
    print(f"[监视] 结束，共触发 {n_utt} 段", flush=True)


if __name__ == "__main__":
    main()
