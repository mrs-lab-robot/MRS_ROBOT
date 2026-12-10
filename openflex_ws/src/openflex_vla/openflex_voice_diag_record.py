#!/usr/bin/env python3
"""诊断录音：并行录制多个 PulseAudio 源，统计电平并用 whisper 转写。

用途：判断用户的声音到底进了哪一个麦克风源（换了设备后识别不到「你好」）。

用法：
  python3 openflex_voice_diag_record.py --sec 45 --transcribe
  # 结果：/tmp/diag/<name>.wav + 每个源的 RMS 统计 + 可选 whisper 转写
"""
import argparse
import array
import os
import subprocess
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from openflex_voice_receiver import DEFAULT_MODEL  # noqa: E402

SOURCES = {
    "onboard_generic1": "alsa_input.pci-0000_c6_00.6.HiFi__hw_Generic_1__source",
    "usb_camera": "alsa_input.usb-DE475C4A_P050303_SN0002_2K_USB_Camera_DE475C4A_P050303_SN0002-02.mono-fallback",
    "onboard_acp63": "alsa_input.pci-0000_c6_00.6.HiFi__hw_acp63__source",
}
RATE = 16000


def rms_stats(samples):
    if not samples:
        return 0.0, 0.0
    n = len(samples)
    mean = sum(samples) / n
    var = sum((s - mean) ** 2 for s in samples) / n
    rms = var ** 0.5
    peak = max(abs(s) for s in samples)
    return rms, peak


def record_one(name, device, sec, outdir):
    raw = os.path.join(outdir, name + ".raw")
    cmd = ["parec", "--device", device, "--format=s16le",
           f"--rate={RATE}", "--channels=1"]
    with open(raw, "wb") as f:
        try:
            proc = subprocess.Popen(cmd, stdout=f, stderr=subprocess.DEVNULL)
        except OSError as e:
            print(f"[诊断] {name} 启动失败: {e}", flush=True)
            return None
        try:
            proc.wait(timeout=sec + 5)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
    wav = os.path.join(outdir, name + ".wav")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                    "-f", "s16le", "-ar", str(RATE), "-ac", "1",
                    "-i", raw, wav], check=False)
    return wav


def analyze_wav(wav):
    raw = wav[:-4] + ".raw"
    samples = []
    with open(raw, "rb") as f:
        data = f.read()
    arr = array.array("h")
    arr.frombytes(data[:len(data) - (len(data) % 2)])
    samples = arr.tolist()
    rms, peak = rms_stats(samples)
    # 每秒 RMS 曲线（找语音尖峰）
    per_sec = []
    n = RATE
    for i in range(0, len(samples), n):
        seg = samples[i:i + n]
        if not seg:
            break
        r, _ = rms_stats(seg)
        per_sec.append(int(r))
    return rms, peak, per_sec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sec", type=int, default=45)
    ap.add_argument("--transcribe", action="store_true")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    args = ap.parse_args()

    outdir = "/tmp/diag"
    os.makedirs(outdir, exist_ok=True)
    for name in SOURCES:
        for ext in ("raw", "wav"):
            p = os.path.join(outdir, f"{name}.{ext}")
            if os.path.exists(p):
                os.remove(p)

    print(f"[诊断] 开始并行录制 {args.sec} 秒，请现在对着麦克风说「你好」...",
          flush=True)
    procs = {}
    for name, dev in SOURCES.items():
        raw = os.path.join(outdir, name + ".raw")
        f = open(raw, "wb")
        cmd = ["parec", "--device", dev, "--format=s16le",
               f"--rate={RATE}", "--channels=1"]
        try:
            p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.DEVNULL)
            procs[name] = (p, f)
            print(f"[诊断]   {name}: {dev} (pid={p.pid})", flush=True)
        except OSError as e:
            print(f"[诊断]   {name} 启动失败: {e}", flush=True)

    for name, (p, f) in procs.items():
        try:
            p.wait(timeout=args.sec + 5)
        except subprocess.TimeoutExpired:
            p.terminate()
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
        f.close()

    print("[诊断] 录制完成，分析中...", flush=True)
    results = {}
    for name in procs:
        raw = os.path.join(outdir, name + ".raw")
        wav = os.path.join(outdir, name + ".wav")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                        "-f", "s16le", "-ar", str(RATE), "-ac", "1",
                        "-i", raw, wav], check=False)
        rms, peak, per_sec = analyze_wav(wav)
        results[name] = (rms, peak, per_sec)
        print(f"[诊断] {name}: 平均RMS={rms:.0f} 峰值={peak} 每秒RMS={per_sec}",
              flush=True)

    if args.transcribe:
        from faster_whisper import WhisperModel
        model = WhisperModel(args.model, device="cpu", compute_type="int8")
        for name in results:
            wav = os.path.join(outdir, name + ".wav")
            segs, _info = model.transcribe(wav, language="zh", beam_size=5,
                                           vad_filter=False)
            text = "".join(s.text for s in segs).strip()
            print(f"[诊断] {name} 转写: {text or '(空)'}", flush=True)


if __name__ == "__main__":
    main()
