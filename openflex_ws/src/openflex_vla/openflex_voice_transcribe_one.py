#!/usr/bin/env python3
"""转写单个 wav 文件（诊断用）。用法：python3 openflex_voice_transcribe_one.py <wav>"""
import sys

MODEL = "/home/1024201092WYH/openflex_all/openflex_ws/models/faster-whisper-small"


def main():
    path = sys.argv[1]
    from faster_whisper import WhisperModel
    model = WhisperModel(MODEL, device="cpu", compute_type="int8")
    segs, _info = model.transcribe(path, language="zh", beam_size=5,
                                   vad_filter=False)
    text = "".join(s.text for s in segs).strip()
    print(text if text else "(空)")


if __name__ == "__main__":
    main()
