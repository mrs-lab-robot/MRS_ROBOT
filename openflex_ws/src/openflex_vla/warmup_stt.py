#!/usr/bin/env python3
"""STT 预热：下载/加载 faster-whisper small 模型并跑一次识别，确认可用。"""
import array
import math
import os
import sys
import time
import wave

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MODEL = os.path.normpath(
    os.path.join(SCRIPT_DIR, "..", "..", "models", "faster-whisper-small"))

t0 = time.time()
import faster_whisper  # noqa: E402
print("import", round(time.time() - t0, 2), flush=True)

t1 = time.time()
model_path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_MODEL
model = faster_whisper.WhisperModel(model_path, device="cpu", compute_type="int8")
print("model loaded", round(time.time() - t1, 2), flush=True)

# 生成 1 秒 440Hz 正弦波做冒烟测试
samples = array.array("h", [int(8000 * math.sin(2 * math.pi * 440 * i / 16000))
                            for i in range(16000)])
with wave.open("/tmp/tone.wav", "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(16000)
    w.writeframes(samples.tobytes())

segs, info = model.transcribe("/tmp/tone.wav", language="zh", beam_size=5,
                              vad_filter=False)
print("transcribe done lang=", info.language,
      "text=", "".join(s.text for s in segs).strip(), flush=True)
print("WARMUP_OK", flush=True)
