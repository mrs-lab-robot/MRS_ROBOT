"""Low-latency OAR3/H.264 access-unit reassembly for the existing VR forwarder."""

from dataclasses import dataclass
import struct


RTP_HEADER_SIZE = 12
CHUNK_HEADER_SIZE = 32
CHUNK_PAYLOAD_SIZE = 1156
MAX_FRAME_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class AccessUnit:
    payload: bytes
    frame_index: int
    timestamp_ns: int
    width: int
    height: int
    keyframe: bool
    layout: str


class Oar3Assembler:
    def __init__(self):
        self.pending = None
        self.last_frame_index = None
        self.last_timestamp_ns = 0
        self.waiting_for_keyframe = True
        self.frames_received = 0
        self.chunks_received = 0
        self.chunks_lost = 0

    def push(self, packet: bytes) -> AccessUnit | None:
        if len(packet) < RTP_HEADER_SIZE + CHUNK_HEADER_SIZE or packet[0] >> 6 != 2:
            return None
        if packet[12:16] != b"OAR3" or packet[16] != 1 or packet[17] != 1:
            return None  # OAR3 version 1, H.264 codec only.
        flags = packet[18]
        layout_id = packet[19]
        if layout_id not in (1, 2, 3):
            return None
        frame_index, frame_size, chunk_index, chunk_count, width, height, timestamp_ns = struct.unpack_from(
            ">IIHHHHQ", packet, 20
        )
        expected_chunks = (frame_size + CHUNK_PAYLOAD_SIZE - 1) // CHUNK_PAYLOAD_SIZE
        payload = packet[RTP_HEADER_SIZE + CHUNK_HEADER_SIZE:]
        expected_bytes = min(CHUNK_PAYLOAD_SIZE, frame_size - chunk_index * CHUNK_PAYLOAD_SIZE)
        if (
            frame_size <= 0 or frame_size > MAX_FRAME_BYTES or not width or not height
            or chunk_count != expected_chunks or chunk_index >= chunk_count
            or len(payload) != expected_bytes
        ):
            return None
        latest_timestamp_ns = self.last_timestamp_ns
        if self.pending is not None:
            latest_timestamp_ns = max(latest_timestamp_ns, self.pending["metadata"][5])
        if timestamp_ns < latest_timestamp_ns:
            return None
        if (
            (self.last_frame_index is not None and frame_index <= self.last_frame_index)
            or (self.pending is not None and frame_index < self.pending["metadata"][0])
        ):
            if not flags & 1 or timestamp_ns <= latest_timestamp_ns:
                return None
            self.last_frame_index = None
            self.waiting_for_keyframe = True
        if self.last_frame_index is not None and frame_index > self.last_frame_index + 1:
            self.waiting_for_keyframe = True

        metadata = (frame_index, frame_size, chunk_count, width, height, timestamp_ns, flags, layout_id)
        if self.pending is not None and self.pending["metadata"] != metadata:
            self.chunks_lost += self.pending["metadata"][2] - len(self.pending["received"])
            self.pending = None
            self.waiting_for_keyframe = True

        if self.pending is None:
            if self.waiting_for_keyframe and not flags & 1:
                return None
            self.pending = {"metadata": metadata, "payload": bytearray(frame_size), "received": set()}
        if chunk_index not in self.pending["received"]:
            start = chunk_index * CHUNK_PAYLOAD_SIZE
            self.pending["payload"][start:start + len(payload)] = payload
            self.pending["received"].add(chunk_index)
            self.chunks_received += 1
        if len(self.pending["received"]) != chunk_count:
            return None

        frame_bytes = bytes(self.pending["payload"])
        self.pending = None
        self.waiting_for_keyframe = False
        self.last_frame_index = frame_index
        self.last_timestamp_ns = timestamp_ns
        self.frames_received += 1
        return AccessUnit(frame_bytes, frame_index, timestamp_ns, width, height,
                          bool(flags & 1), {1: "mono", 2: "side_by_side",
                                           3: "equirectangular_sbs"}[layout_id])


def codec_from_sps(payload: bytes) -> str | None:
    """The H.264 codec string from SPS profile/constraint/level in an Annex-B AU."""
    offset = 0
    while True:
        start = payload.find(b"\x00\x00\x01", offset)
        if start < 0:
            return None
        nal = start + 3
        if nal + 4 <= len(payload) and payload[nal] & 0x1F == 7:
            return "avc1." + payload[nal + 1:nal + 4].hex().upper()
        offset = nal + 1


def pack_browser_frame(payload: bytes, keyframe: bool, timestamp_ns: int) -> bytes:
    """Flags + timestamp in microseconds + unchanged Annex-B access unit."""
    return struct.pack(">BQ", int(keyframe), timestamp_ns // 1000) + payload
