#!/usr/bin/env python3
"""
OpenFlex 语音交互 —— 音频 I/O 基础模块（稳定版）

设计原则（针对本机踩过的坑）:
  1. 麦克风录音走 ALSA 直连 hw:N,0，绕过 PulseAudio（本机 pulse 录音通道曾多次失灵，
     直接走硬件电平高、稳定、不受 NoMachine 干扰）。
  2. 喇叭播放走 PulseAudio 默认 sink，但每次播放前都:
       - 把默认 sink 重新指回 USB 喇叭（防被 NoMachine/HDMI 抢回）
       - 把音量强制拉到指定百分比（防被其它程序重置为 0% 静音）
  3. 设备都按 USB 序列号 20170726905923 动态发现，不写死 card 编号（重插/重启编号会漂）。

依赖: 仅 Python3 标准库 + 系统自带的 arecord/aplay/pactl/ffmpeg（本机均已确认存在）。

用法:
  python3 openflex_audio.py devices               # 打印发现的设备
  python3 openflex_audio.py volume [百分比]        # 设置喇叭音量（默认 50）
  python3 openflex_audio.py record out.wav [秒]    # 录音（48k 单声道）
  python3 openflex_audio.py record16k out.wav [秒] # 录音并重采样为 16k 单声道（喂 STT）
  python3 openflex_audio.py play in.wav [--volume] # 播放
  python3 openflex_audio.py loopback [秒]          # 录音 + 回放（自测听自己声音）

可作为模块导入:
  from openflex_audio import record, record16k, play, ensure_output, find_capture_device
"""

import argparse
import array
import math
import os
import re
import subprocess
import sys
import tempfile
import wave

USB_SERIAL = "20170726905923"   # 外插 USB 麦克风+喇叭一体设备的序列号（稳定标识）
DEFAULT_RATE = 48000            # USB 设备原生采样率（固定 48k，不可改）
DEFAULT_CHANNELS = 1            # 麦克风为单声道
DEFAULT_VOLUME_PCT = 50


def _run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


# --------------------------------------------------------------------------- #
# 设备发现
# --------------------------------------------------------------------------- #
def find_capture_device():
    """在 `arecord -l` 里定位 USB 麦克风，返回 ALSA 设备名 'hw:N,0'；找不到返回 None。"""
    out = (_run(["arecord", "-l"]).stdout or "") + (_run(["arecord", "-l"]).stderr or "")
    for line in out.splitlines():
        if "card" in line and "USB" in line:
            m = re.search(r"card\s+(\d+)", line)
            if m:
                return "hw:%s,0" % m.group(1)
    return None


def find_usb_sink():
    """在 pactl 里定位 USB 喇叭 sink（稳定名）；找不到返回 None。"""
    out = (_run(["pactl", "list", "short", "sinks"]).stdout or "")
    for line in out.splitlines():
        if USB_SERIAL in line and ".monitor" not in line:
            return line.split()[1]
    return None


def find_usb_source():
    """在 pactl 里定位 USB 麦克风 source（稳定名）；找不到返回 None。"""
    out = (_run(["pactl", "list", "short", "sources"]).stdout or "")
    for line in out.splitlines():
        if USB_SERIAL in line and ".monitor" not in line:
            return line.split()[1]
    return None


# --------------------------------------------------------------------------- #
# 输出（喇叭）
# --------------------------------------------------------------------------- #
def ensure_output(percent=DEFAULT_VOLUME_PCT):
    """把默认 sink 指回 USB 喇叭并把音量固定到 percent，返回 sink 名（或 None）。"""
    sink = find_usb_sink()
    if sink:
        _run(["pactl", "set-default-sink", sink])
        _run(["pactl", "set-sink-volume", sink, "%d%%" % int(percent)])
    return sink


def _to_stereo48k(src):
    """把任意 wav 统一转成 48k 立体声 S16_LE。

    本机外插 USB 喇叭实测：只有立体声(2ch) 48k 的 wav 才能稳定出声，
    单声道(1ch)文件经 aplay→PulseAudio 会静音（信道映射失效）。
    所以播放前一律转成与「已确认能响的 beep」完全相同的格式。
    """
    tmp = os.path.join(tempfile.gettempdir(), "openflex_play_stereo.wav")
    r = _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
              "-i", src, "-ar", str(DEFAULT_RATE), "-ac", "2",
              "-c:a", "pcm_s16le", tmp])
    if r.returncode != 0:
        raise RuntimeError("转立体声失败: %s" % (r.stderr or "").strip())
    return tmp


def play(wav_path, volume_pct=DEFAULT_VOLUME_PCT):
    """播放 wav（统一转 48k 立体声后经 PulseAudio 到 USB 喇叭），返回 aplay 退出码。"""
    ensure_output(volume_pct)
    stereo = _to_stereo48k(wav_path)
    try:
        return _run(["aplay", stereo]).returncode
    finally:
        try:
            os.remove(stereo)
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# 输入（麦克风）
# --------------------------------------------------------------------------- #
def record(duration_sec, out_path, device=None, rate=DEFAULT_RATE, channels=DEFAULT_CHANNELS):
    """录音到 out_path（默认 48k 单声道，直连 USB 麦克风）。"""
    device = device or find_capture_device()
    if not device:
        # 兜底：走 PulseAudio 默认源
        device = "default"
    cmd = ["arecord", "-D", device, "-d", str(int(duration_sec)),
           "-f", "S16_LE", "-c", str(channels), "-r", str(rate), out_path]
    r = _run(cmd)
    if r.returncode != 0:
        raise RuntimeError("录音失败(%s): %s" % (device, (r.stderr or "").strip()))
    return out_path


def record16k(duration_sec, out_path, target_mean_db=-18.0):
    """录音并重采样到 16k 单声道，并做数字增益补偿（供 STT 用）。

    本机外插麦克风的硬件增益是固定的（amixer 的 'Mic' 音量旋钮对 hw:N,0 直录无效，
    实测 20% 和 90% 录出来电平完全一样），录出来偏小（mean 常只有 -30~-35dB）。
    所以这里在软件里按 mean 电平补增益，抬到 target_mean_db（默认 -18dB），
    只抬不压、最多 +30dB，避免把纯静音放大成一片噪声。
    """
    tmp = os.path.join(tempfile.gettempdir(), "openflex_48k_tmp.wav")
    try:
        record(duration_sec, tmp)
        mean_db, _ = wav_level(tmp)
        gain = target_mean_db - mean_db
        gain = max(0.0, min(30.0, gain))
        r = _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                  "-i", tmp, "-af", "volume=%.1fdB" % gain,
                  "-ar", "16000", "-ac", "1", out_path])
        if r.returncode != 0:
            raise RuntimeError("重采样失败: %s" % r.stderr.strip())
        return out_path
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def wav_level(wav_path):
    """返回 (mean_db, max_db)，用于判断是否录到了有效声音。"""
    with wave.open(wav_path, "rb") as w:
        n = w.getnframes()
        if n == 0:
            return -120.0, -120.0
        data = w.readframes(n)
        width = w.getsampwidth()
        samples = array.array("h" if width == 2 else "b", data)
    peak = max((abs(int(s)) for s in samples), default=0)
    if peak == 0:
        return -120.0, -120.0
    max_db = 20.0 * math.log10(peak / 32767.0)
    rms = math.sqrt(sum(s * s for s in samples) / len(samples)) if samples else 0.0
    mean_db = 20.0 * math.log10(rms / 32767.0) if rms > 0 else -120.0
    return mean_db, max_db


# --------------------------------------------------------------------------- #
# 自测
# --------------------------------------------------------------------------- #
def loopback(duration_sec=5, volume_pct=DEFAULT_VOLUME_PCT):
    path = os.path.join(tempfile.gettempdir(), "openflex_loopback.wav")
    print("[1/3] 开始录音 %d 秒，请对着外插麦克风说话..." % int(duration_sec))
    record(duration_sec, path)
    mean_db, max_db = wav_level(path)
    print("[2/3] 录音电平: mean %.1f dB, max %.1f dB" % (mean_db, max_db))
    print("[3/3] 回放中（喇叭音量 %d%%）..." % int(volume_pct))
    rc = play(path, volume_pct)
    os.remove(path)
    print("回放结束 (aplay rc=%d)" % rc)
    return rc


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="OpenFlex 音频 I/O（语音交互基础）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("devices", help="打印发现的设备")
    p = sub.add_parser("volume", help="设置喇叭音量")
    p.add_argument("percent", nargs="?", type=int, default=DEFAULT_VOLUME_PCT)

    p = sub.add_parser("record", help="录音（48k 单声道）")
    p.add_argument("out", help="输出 wav 路径")
    p.add_argument("seconds", nargs="?", type=int, default=5)

    p = sub.add_parser("record16k", help="录音并转 16k 单声道（STT 用）")
    p.add_argument("out", help="输出 wav 路径")
    p.add_argument("seconds", nargs="?", type=int, default=5)

    p = sub.add_parser("play", help="播放 wav")
    p.add_argument("wav", help="wav 路径")
    p.add_argument("--volume", type=int, default=DEFAULT_VOLUME_PCT)

    p = sub.add_parser("loopback", help="录音 + 回放自测")
    p.add_argument("seconds", nargs="?", type=int, default=5)

    args = ap.parse_args()

    if args.cmd == "devices":
        print("capture(录音):", find_capture_device() or "(未找到, 将回退 default)")
        print("sink(喇叭):   ", find_usb_sink() or "(未找到)")
        print("source(麦克风):", find_usb_source() or "(未找到)")
    elif args.cmd == "volume":
        sink = ensure_output(args.percent)
        print("喇叭 %s 音量设为 %d%%" % (sink or "default", args.percent))
    elif args.cmd == "record":
        record(args.seconds, args.out)
        mean_db, max_db = wav_level(args.out)
        print("已保存 %s (mean %.1f dB, max %.1f dB)" % (args.out, mean_db, max_db))
    elif args.cmd == "record16k":
        record16k(args.seconds, args.out)
        mean_db, max_db = wav_level(args.out)
        print("已保存 %s @16k (mean %.1f dB, max %.1f dB)" % (args.out, mean_db, max_db))
    elif args.cmd == "play":
        sys.exit(play(args.wav, args.volume))
    elif args.cmd == "loopback":
        sys.exit(loopback(args.seconds))


if __name__ == "__main__":
    main()
