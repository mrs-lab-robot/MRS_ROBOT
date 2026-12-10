#!/usr/bin/env python3
"""测试用：把本地 16-bit 单声道 WAV 按头显协议发到接收端（模拟头显麦克风）。"""

import argparse
import socket
import struct
import time
import wave

MAGIC_START = b"AUD0"
MAGIC_DATA = b"AUD1"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wav")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5700)
    ap.add_argument("--chunk", type=int, default=512)
    args = ap.parse_args()

    wf = wave.open(args.wav, "rb")
    rate = wf.getframerate()
    ch = wf.getnchannels()
    sw = wf.getsampwidth()
    assert sw == 2 and ch == 1, f"需要 16-bit 单声道 WAV，实际 sw={sw} ch={ch}"

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    dst = (args.host, args.port)

    # AUD0 启动包：magic + rate + ch + fmt(1=PCM16)
    sock.sendto(MAGIC_START + struct.pack("<III", rate, ch, 1), dst)
    time.sleep(0.1)

    seq = 0
    total = 0
    while True:
        raw = wf.readframes(args.chunk)
        if not raw:
            break
        sock.sendto(MAGIC_DATA + struct.pack("<II", seq, rate) + raw, dst)
        seq += 1
        total += len(raw)
        time.sleep(args.chunk / rate)  # 实时节奏发送

    # 结尾补 1.5s 静音，模拟连续麦克风流，让接收端 VAD 有足够静音判定句子结束
    silence = b"\x00\x00" * args.chunk
    tail_pkts = int(1.5 * rate / args.chunk)
    for _ in range(tail_pkts):
        sock.sendto(MAGIC_DATA + struct.pack("<II", seq, rate) + silence, dst)
        seq += 1
        time.sleep(args.chunk / rate)

    print(f"sent {seq} packets, {total} bytes @ {rate} Hz")


if __name__ == "__main__":
    main()
