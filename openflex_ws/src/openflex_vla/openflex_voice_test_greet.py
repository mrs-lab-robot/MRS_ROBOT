#!/usr/bin/env python3
"""语音测试程序：对着麦克风说「你好」，机器人用扬声器回复「欢迎光临」。

复用 openflex_voice_receiver 的麦克风采集(MicReceiver/parec)、VAD 和 TTS(spd-say)，
只加了一条关键词→回复规则。跑之前先把常驻的 openflex_voice_receiver 停掉，
避免两个进程同时抢麦克风导致重复回复。

用法：
  python3 openflex_voice_test_greet.py                    # 说「你好」→ 播「欢迎光临」
  python3 openflex_voice_test_greet.py --vad-threshold-mult 10 --vad-min-rms 800  # 更高门限
"""

import argparse
import os
import sys
import tempfile
import threading

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from openflex_voice_receiver import (  # noqa: E402
    DEFAULT_MODEL,
    MicReceiver,
    _tts_reply_async,
    save_wav,
)

# 关键词 → 回复规则（子串匹配，命中即用该回复）
RULES = (
    ("你好", "欢迎光临"),
    ("hello", "welcome"),
)


def main():
    ap = argparse.ArgumentParser(description="语音测试：你好 → 欢迎光临")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--language", default="zh")
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--compute-type", default="int8")
    ap.add_argument("--mic-device", default="")
    ap.add_argument("--tts-lang", default="zh")
    # 调高后的 VAD 门限，压环境音误识别
    ap.add_argument("--vad-threshold-mult", type=float, default=5.0)
    ap.add_argument("--vad-min-rms", type=float, default=300.0)
    ap.add_argument("--vad-start-frames", type=int, default=5)
    ap.add_argument("--vad-end-silence", type=float, default=0.8)
    ap.add_argument("--vad-min-sec", type=float, default=0.4)
    ap.add_argument("--vad-rearm", type=float, default=0.8)
    args = ap.parse_args()

    print(f"[测试] 加载模型 {args.model} ...", flush=True)
    from faster_whisper import WhisperModel
    model = WhisperModel(args.model, device=args.device,
                         compute_type=args.compute_type)

    vad_kwargs = {
        "start_frames": args.vad_start_frames,
        "end_silence_sec": args.vad_end_silence,
        "min_sec": args.vad_min_sec,
        "rearm_sec": args.vad_rearm,
        "threshold_mult": args.vad_threshold_mult,
        "min_rms": args.vad_min_rms,
    }
    mic = MicReceiver(device=args.mic_device or None, vad_kwargs=vad_kwargs)
    print(f"[测试] 就绪，门限 threshold_mult={args.vad_threshold_mult} "
          f"min_rms={args.vad_min_rms}。对着麦克风说「你好」...", flush=True)

    tmp = os.path.join(tempfile.gettempdir(), "openflex_test_utterance.wav")
    for utt in mic.iter_utterances():
        save_wav(tmp, utt, mic.rate)
        try:
            segments, info = model.transcribe(
                tmp, language=args.language, beam_size=5, vad_filter=False)
            text = "".join(seg.text for seg in segments).strip()
        except Exception as e:  # noqa: BLE001
            print(f"[识别] 出错: {e}", flush=True)
            continue
        if not text:
            continue
        print(f"[识别] {text}", flush=True)

        reply = None
        for kw, rep in RULES:
            if kw in text:
                reply = rep
                break
        if reply:
            print(f"[回复] {reply}", flush=True)
            threading.Thread(target=_tts_reply_async,
                             args=(reply, args.tts_lang, mic.tts_active),
                             daemon=True).start()
        else:
            print("[回复] (无匹配规则，仅打印)", flush=True)


if __name__ == "__main__":
    main()
