#!/usr/bin/env python3
"""OpenFlex 语音助手（跑在 WYH 上）。

作用：
  1. 从本机麦克风采集音频（PulseAudio parec，16kHz 单声道），不再依赖头显麦克风；
     也可用 --source udp 回退到头显 UDP:5700（协议见 MicAudioStreamer.cpp）。
  2. 用能量 VAD 把连续音频切成一句句的「话音段」（含回声抑制，见下）。
  3. 每句话交给 faster-whisper 识别成文字，打印出来，并可选：
     - 写入任务文件 /tmp/openflex_task.txt（接到 GR00T 语言条件，--task-file）
     - 发布到 ROS2 String 话题（接到机器人/下游，--ros-topic）
     - 追加写入 JSONL 日志（--log）
     - 用扬声器朗读回复（spd-say TTS，--tts/--no-tts）

用法：
  python3 openflex_voice_receiver.py                          # 麦克风→识别→TTS 回复
  python3 openflex_voice_receiver.py --source udp             # 回退到头显 UDP
  python3 openflex_voice_receiver.py --no-tts                 # 只识别不朗读
  python3 openflex_voice_receiver.py --mic-device <source名>  # 指定麦克风
  python3 openflex_voice_receiver.py --vad-rearm 1.0 --vad-threshold-mult 6.0   # 降噪调参

VAD 降噪说明（针对回声重触发 + 环境音误识）：
  - rearm（强制静音期）：一句话结束后强制一小段静音才允许下一句开始，压掉回声/混响的
    立即重触发。默认 0.8s。
  - TTS 播放期间自动丢弃麦克风输入并重置 VAD，避免把机器人自己的语音识别进去。
  - threshold_mult / min_rms：抬高语音门限，压掉较安静的环境音。默认 5.0x / 300。
  - start_frames：需连续 5 帧（100ms）超门限才认定语音开始，压掉瞬时噪声。默认 5。

依赖：pip install --user faster-whisper；麦克风走 parec（pulseaudio-utils），TTS 走 spd-say
（speech-dispatcher）；ROS2 转发需要 source /opt/ros/humble 后运行。
"""

import argparse
import array
import json
import math
import os
import queue
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave

# HuggingFace 直连在国内常被墙，默认走镜像；可用环境变量 HF_ENDPOINT 覆盖。
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

MAGIC_START = b"AUD0"
MAGIC_DATA = b"AUD1"
HEADER_SIZE = 12  # magic(4) + seq(4) + rate(4)

# 默认本地模型目录（脚本位于 .../src/openflex_vla/ 下，模型放 .../models/）。
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MODEL = os.path.normpath(
    os.path.join(SCRIPT_DIR, "..", "..", "models", "faster-whisper-small"))


def _rms(samples):
    if not samples:
        return 0.0
    return math.sqrt(sum(float(s) * float(s) for s in samples) / len(samples))


class EnergyVAD:
    """能量 VAD：自适应噪声底 + 语音门限 + 结束静音 + 回声抑制(rearm)。

    rearm 是解决「一句被切成多段 / 回声重复识别」的关键：一句话结束（或一段被丢弃）后，
    强制一段静音才允许新语音开始，这样刚说完话的混响/回声不会立即重新触发。
    """

    def __init__(self, rate=16000, frame_ms=20, start_frames=5,
                 end_silence_sec=0.8, pre_roll_sec=0.5, min_sec=0.4, max_sec=15.0,
                 threshold_mult=5.0, min_rms=300.0, rearm_sec=0.8):
        self.rate = rate
        self.frame_len = max(1, int(rate * frame_ms / 1000.0))
        self.start_frames = max(1, start_frames)
        self.end_silence_frames = max(1, int(end_silence_sec * 1000.0 / frame_ms))
        self.pre_roll_len = int(rate * pre_roll_sec)
        self.min_frames = int(min_sec * 1000.0 / frame_ms)
        self.max_frames = int(max_sec * 1000.0 / frame_ms)
        self.threshold_mult = threshold_mult
        self.min_rms = min_rms
        self.rearm_frames = max(0, int(rearm_sec * 1000.0 / frame_ms))

        self.noise_floor = None
        self.threshold = self.min_rms
        self.pre_roll = []          # 语音开始前保留的一段，防止切掉字头
        self.utterance = []         # 当前话音段样本
        self.speech_run = 0         # 连续语音帧计数（用于起始判定）
        self.silence_run = 0        # 连续静音帧计数（用于结束判定）
        self.rearm = 0              # 结束后的强制静音帧计数（回声抑制）
        self.in_speech = False
        self._partial = []          # 凑不满一帧的零头采样，跨 process 调用缓存

    def _adapt_noise(self, rms):
        if self.noise_floor is None:
            self.noise_floor = max(rms, 1.0)
        else:
            self.noise_floor = 0.95 * self.noise_floor + 0.05 * rms
        self.threshold = max(self.noise_floor * self.threshold_mult, self.min_rms)

    def _push_pre_roll(self, frame):
        self.pre_roll.extend(frame)
        if len(self.pre_roll) > self.pre_roll_len:
            del self.pre_roll[:len(self.pre_roll) - self.pre_roll_len]

    def process(self, samples):
        """喂入一段 int16 样本，返回本次触发的话音段（list of int16）列表。"""
        events = []
        buf = self._partial + list(samples)
        while len(buf) >= self.frame_len:
            frame = buf[:self.frame_len]
            del buf[:self.frame_len]
            rms = _rms(frame)

            if self.rearm > 0:
                # 刚结束一句后的强制静音期：冻结噪声底、不触发新语音（防回声/混响重触发），
                # 只保留 pre_roll 新鲜度，保证下一句字头不丢。
                self.rearm -= 1
                self._push_pre_roll(frame)
                continue

            if not self.in_speech:
                self._push_pre_roll(frame)
                if rms > self.threshold:
                    self.speech_run += 1
                    if self.speech_run >= self.start_frames:
                        self.in_speech = True
                        self.utterance = list(self.pre_roll)
                        self.speech_run = 0
                        self.silence_run = 0
                else:
                    # 只在低于门限的噪声帧更新噪声底，避免语音起始阶段阈值追着语音往上爬
                    self.speech_run = 0
                    self._adapt_noise(rms)
            else:
                self.utterance.extend(frame)
                if rms > self.threshold:
                    self.silence_run = 0
                else:
                    self.silence_run += 1
                done = self.silence_run >= self.end_silence_frames
                done = done or len(self.utterance) >= self.max_frames * self.frame_len
                if done:
                    if len(self.utterance) >= self.min_frames * self.frame_len:
                        events.append(self.utterance)
                    # 无论是否采纳，都进入 rearm，避免短噪声段结束后立即重触发
                    self.in_speech = False
                    self.utterance = []
                    self.silence_run = 0
                    self.speech_run = 0
                    self.rearm = self.rearm_frames
        self._partial = buf
        return events


class AudioReceiver:
    def __init__(self, host, port, vad_kwargs=None):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((host, port))
        self.sock.settimeout(0.2)
        self.rate = 16000
        self.vad_kwargs = vad_kwargs or {}
        self.vad = EnergyVAD(rate=self.rate, **self.vad_kwargs)
        self.last_seq = -1
        self.started = False

    def _handle_start(self, data):
        if len(data) >= 16:
            rate, ch, fmt = struct.unpack_from("<III", data, 4)
            self.rate = rate if rate else 16000
            self.vad = EnergyVAD(rate=self.rate, **self.vad_kwargs)
            self.last_seq = -1
            self.started = True
            print(f"[语音] 收到音频流启动包: rate={self.rate} ch={ch} fmt={fmt}")

    def _handle_data(self, data):
        if len(data) <= HEADER_SIZE:
            return []
        seq, rate = struct.unpack_from("<II", data, 4)
        # 跳过乱序/重复包（重连后 seq 归零，由 AUD0 重置状态）
        if self.last_seq >= 0 and seq <= self.last_seq and (self.last_seq - seq) < 100000:
            return []
        self.last_seq = seq
        pcm = data[HEADER_SIZE:]
        if len(pcm) % 2 != 0:
            pcm = pcm[:len(pcm) - 1]
        samples = array.array("h")
        samples.frombytes(pcm)
        return self.vad.process(samples.tolist())

    def iter_utterances(self):
        """阻塞迭代，yield 出每个话音段样本。"""
        while True:
            try:
                data, addr = self.sock.recvfrom(65536)
            except socket.timeout:
                continue
            if data.startswith(MAGIC_START):
                self._handle_start(data)
            elif data.startswith(MAGIC_DATA):
                for utt in self._handle_data(data):
                    yield utt


class MicReceiver:
    """从本机 PulseAudio 麦克风采集 16kHz 单声道 PCM，送入同一个 VAD。

    默认用 PulseAudio 默认 source（`pactl set-default-source` 可切换），
    也可用 `--mic-device` 指定某个 source 名（`pactl list short sources` 查看）。
    采集走 `parec` 子进程输出原始 int16，自带重采样到 16k/mono。
    """

    def __init__(self, device=None, vad_kwargs=None):
        self.device = device
        self.vad_kwargs = vad_kwargs or {}
        self.rate = 16000
        self.vad = EnergyVAD(rate=self.rate, **self.vad_kwargs)
        self.tts_active = threading.Event()  # TTS 播放期间置位，丢弃麦克风回声
        self._proc = None

    def _spawn(self):
        cmd = ["parec", "--format=s16le", "--rate=16000", "--channels=1"]
        if self.device:
            cmd += ["--device", self.device]
        self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL)
        print(f"[语音] 麦克风采集启动: {' '.join(cmd)} (pid={self._proc.pid})", flush=True)

    def _reset_vad(self):
        self.vad = EnergyVAD(rate=self.rate, **self.vad_kwargs)

    def iter_utterances(self):
        """阻塞迭代，yield 出每个话音段样本（TTS 播放期间丢弃麦克风输入）。"""
        self._spawn()
        buf = b""
        while True:
            if self._proc is None or self._proc.poll() is not None:
                print("[语音] 麦克风采集进程退出，2 秒后重连...", flush=True)
                time.sleep(2)
                self._spawn()
                buf = b""
                continue
            try:
                chunk = self._proc.stdout.read1(4096)
            except OSError:
                chunk = b""
            if not chunk:
                time.sleep(0.02)
                continue
            buf += chunk
            n = len(buf) - (len(buf) % 2)
            if n < 2:
                continue
            samples = array.array("h")
            samples.frombytes(buf[:n])
            buf = buf[n:]
            if self.tts_active.is_set():
                # 播放机器人自己的语音时丢弃麦克风音频，避免回声被再次识别
                self._reset_vad()
                continue
            for utt in self.vad.process(samples.tolist()):
                yield utt

    def stop(self):
        """停止采集：结束 parec 子进程（SIGINT/SIGTERM 优雅退出时清理）。"""
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._proc.kill()


# 默认 TTS 声音：edge-tts 的「晓晓」，中文温和女声。
TTS_EDGE_VOICE = os.environ.get("OPENFLEX_TTS_VOICE", "zh-CN-XiaoxiaoNeural")


def _speak_edge(text):
    """用 edge-tts 合成中文温和女声并播放；任何一步失败返回 False。"""
    try:
        import asyncio
        import edge_tts
    except Exception:
        return False
    mp3 = os.path.join(tempfile.gettempdir(), "openflex_tts_reply.mp3")
    wav = os.path.join(tempfile.gettempdir(), "openflex_tts_reply.wav")

    async def _synth():
        await edge_tts.Communicate(text, TTS_EDGE_VOICE).save(mp3)

    try:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(_synth())
        finally:
            loop.close()
        if not os.path.exists(mp3) or os.path.getsize(mp3) == 0:
            return False
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                        "-i", mp3, wav], check=False, timeout=30)
        if not os.path.exists(wav) or os.path.getsize(wav) == 0:
            return False
        subprocess.run(["aplay", "-q", wav], check=False, timeout=60)
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[语音] edge-tts 失败，回退 spd-say: {e}")
        return False


def speak(text, language="zh"):
    """在本机扬声器朗读文字。优先 edge-tts 温和女声，失败回退 spd-say。"""
    if not text:
        return
    if _speak_edge(text):
        return
    cmd = ["spd-say", "-w", "-l", language, text]
    try:
        subprocess.run(cmd, check=False, timeout=60,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:  # noqa: BLE001
        print(f"[语音] TTS 失败: {e}")


def _tts_reply_async(text, language, gate):
    """后台朗读回复；播放期间丢弃麦克风输入（gate 置位），结束后留 0.4s 沉降回声。"""
    if gate is not None:
        gate.set()
    try:
        speak(text, language)
        time.sleep(0.4)
    finally:
        if gate is not None:
            gate.clear()


def write_task_file(path, text):
    """把最新识别文字原子写入任务文件，供 VLA 推理端读取（语音→语言条件）。

    用临时文件 + os.replace 原子替换，避免 GR00T 推理端读到写了一半的内容。
    """
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError as e:
        print(f"[语音] 写任务文件失败: {e}")


def save_wav(path, samples, rate):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(array.array("h", samples).tobytes())


class Ros2Publisher:
    """可选：把识别文字发布到 ROS2 String 话题（std_msgs/String）。

    独立后台线程跑 rclpy node，主循环往队列塞文字即可；线程安全。
    rclpy 未安装 / 未 source ROS2 时静默降级，不影响纯 STT。
    """

    def __init__(self, topic):
        self.topic = topic
        self._q = queue.Queue()
        self._thread = None

    def start(self):
        try:
            import rclpy  # noqa: F401
            from std_msgs.msg import String  # noqa: F401
        except Exception as e:  # noqa: BLE001
            print(f"[语音] 未启用 ROS2 转发（rclpy/std_msgs 不可用: {e}）")
            return False
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="ros2-voice-bridge")
        self._thread.start()
        return True

    def _run(self):
        try:
            import rclpy
            from std_msgs.msg import String
            rclpy.init()
            node = rclpy.create_node("openflex_voice_bridge")
            pub = node.create_publisher(String, self.topic, 10)
            print(f"[语音] ROS2 转发已启用，话题 {self.topic}")
            while rclpy.ok():
                while True:
                    try:
                        text = self._q.get_nowait()
                    except queue.Empty:
                        break
                    msg = String()
                    msg.data = text
                    pub.publish(msg)
                rclpy.spin_once(node, timeout_sec=0.02)
            node.destroy_node()
            rclpy.shutdown()
        except Exception as e:  # noqa: BLE001
            print(f"[语音] ROS2 转发线程退出: {e}")

    def publish(self, text):
        if self._thread is not None:
            self._q.put(text)


def main():
    ap = argparse.ArgumentParser(description="OpenFlex 语音接收端（UDP → VAD → STT → 可选 ROS2）")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=5700)
    ap.add_argument("--model", default=DEFAULT_MODEL,
                    help="模型尺寸名(需联网)或本地目录路径，默认本地 faster-whisper-small")
    ap.add_argument("--language", default="zh", help="zh/en/None")
    ap.add_argument("--device", default="cpu", help="cpu/cuda/auto")
    ap.add_argument("--compute-type", default="int8", help="int8/float32/float16")

    # VAD 降噪调参
    ap.add_argument("--vad-start-frames", type=int, default=5,
                    help="连续超门限帧数才认定语音开始（默认 5，约 100ms）")
    ap.add_argument("--vad-end-silence", type=float, default=0.8,
                    help="结束静音秒数（默认 0.8）")
    ap.add_argument("--vad-min-sec", type=float, default=0.4,
                    help="最短话音段秒数，短于此丢弃（默认 0.4）")
    ap.add_argument("--vad-rearm", type=float, default=0.8,
                    help="一句话结束后的强制静音秒数，压回声重触发（默认 0.8，0=关闭）")
    ap.add_argument("--vad-threshold-mult", type=float, default=5.0,
                    help="语音门限 = max(噪声底 * 倍数, min-rms)，默认 5.0")
    ap.add_argument("--vad-min-rms", type=float, default=300.0,
                    help="语音门限的绝对下限（默认 300）")

    # 音频源（本机麦克风 / 头显 UDP）
    ap.add_argument("--source", choices=("mic", "udp"), default="mic",
                    help="音频输入源：mic=本机麦克风(parec，默认)，udp=头显 UDP:5700")
    ap.add_argument("--mic-device", default="",
                    help="PulseAudio 麦克风 source 名（空=默认 source；pactl list short sources 查看）")

    # TTS 语音回复
    ap.add_argument("--tts", action=argparse.BooleanOptionalAction, default=True,
                    help="识别后用扬声器朗读回复（默认开，--no-tts 关闭）")
    ap.add_argument("--tts-lang", default="zh", help="TTS 语言 ISO 码（spd-say -l，默认 zh）")
    ap.add_argument("--tts-template", default="好的，{text}",
                    help="TTS 回复模板，{text} 替换为识别文字")

    # 机器人转发 / 日志
    ap.add_argument("--ros-topic", default="",
                    help="发布识别文字到该 ROS2 String 话题（空=不启用），如 /openflex/voice_command")
    ap.add_argument("--log", default="",
                    help="把识别结果追加写入该 JSONL 文件（空=不写）")
    ap.add_argument("--task-file", default="/tmp/openflex_task.txt",
                    help="把最新识别文字原子写入该文件，供 VLA(GR00T) 读取为语言任务（空=不写）")
    args = ap.parse_args()

    # stdout 走 QProcess 管道时默认块缓冲，识别结果会卡在缓冲里、直到进程退出才刷出；
    # 改成行缓冲，让 "[识别] ..." 实时流到 GUI 运行诊断，而不是等点「停止」才看到。
    sys.stdout.reconfigure(line_buffering=True)

    receiver = None

    def _stop(signum, frame):
        print("[语音] 收到中断信号，正在退出...", flush=True)
        stop = getattr(receiver, "stop", None)
        if stop is not None:
            stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    print(f"[语音] 加载 faster-whisper 模型 '{args.model}' (device={args.device}, "
          f"compute={args.compute_type}) ...")
    from faster_whisper import WhisperModel
    model = WhisperModel(args.model, device=args.device,
                         compute_type=args.compute_type)
    if args.source == "udp":
        print(f"[语音] 模型就绪，监听 {args.host}:{args.port}，等待头显音频...")
    else:
        print("[语音] 模型就绪，等待麦克风音频...")

    ros_pub = None
    if args.ros_topic:
        ros_pub = Ros2Publisher(args.ros_topic)
        ros_pub.start()

    vad_kwargs = {
        "start_frames": args.vad_start_frames,
        "end_silence_sec": args.vad_end_silence,
        "min_sec": args.vad_min_sec,
        "rearm_sec": args.vad_rearm,
        "threshold_mult": args.vad_threshold_mult,
        "min_rms": args.vad_min_rms,
    }
    if args.source == "udp":
        receiver = AudioReceiver(args.host, args.port, vad_kwargs=vad_kwargs)
    else:
        receiver = MicReceiver(device=args.mic_device or None, vad_kwargs=vad_kwargs)
    tmp = os.path.join(tempfile.gettempdir(), "openflex_utterance.wav")
    for utt in receiver.iter_utterances():
        sec = len(utt) / receiver.rate
        save_wav(tmp, utt, receiver.rate)
        try:
            segments, info = model.transcribe(
                tmp, language=args.language, beam_size=5, vad_filter=False)
            text = "".join(seg.text for seg in segments).strip()
        except Exception as e:  # noqa: BLE001
            print(f"[识别] 出错: {e}")
            continue
        try:
            os.remove(tmp)
        except OSError:
            pass

        if not text:
            print("[识别] (空)")
            continue
        print(f"[识别] {text}")

        if ros_pub:
            ros_pub.publish(text)
        if args.task_file:
            write_task_file(args.task_file, text)
        if args.tts:
            reply = args.tts_template.replace("{text}", text)
            gate = getattr(receiver, "tts_active", None)
            if gate is not None and gate.is_set():
                print("[语音] 上一条回复尚未播完，跳过本次朗读", flush=True)
            else:
                threading.Thread(target=_tts_reply_async,
                                 args=(reply, args.tts_lang, gate),
                                 daemon=True).start()
        if args.log:
            rec = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "text": text}
            try:
                with open(args.log, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            except OSError as e:
                print(f"[语音] 写日志失败: {e}")


if __name__ == "__main__":
    main()
