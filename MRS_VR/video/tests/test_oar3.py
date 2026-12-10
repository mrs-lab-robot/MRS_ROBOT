import struct

from MRS_VR.video.oar3 import Oar3Assembler, codec_from_sps, pack_browser_frame


def packet(index, chunk_index, chunk_count, frame, *, key=True, codec=1, layout=1):
    rtp = struct.pack(">BBHII", 0x80, 96, chunk_index, index, 0x4F415833)
    header = struct.pack(">4sBBBBIIHHHHQ", b"OAR3", 1, codec, int(key), layout,
                         index, len(frame), chunk_index, chunk_count, 640, 360, 123_000_000)
    return rtp + header + frame[chunk_index * 1156:(chunk_index + 1) * 1156]


def test_reassembles_out_of_order_chunks_without_transcoding():
    assembler = Oar3Assembler()
    frame = b"\x00\x00\x00\x01\x67\x42\xc0\x1e" + b"x" * 2500
    assert assembler.push(packet(10, 2, 3, frame)) is None
    assert assembler.push(packet(10, 0, 3, frame)) is None
    result = assembler.push(packet(10, 1, 3, frame))
    assert result is not None
    assert result.payload == frame
    assert result.width == 640 and result.height == 360
    assert result.keyframe and result.layout == "mono"


def test_drops_incomplete_frame_then_waits_for_keyframe():
    assembler = Oar3Assembler()
    key = b"K" * 1200
    delta = b"D" * 1200
    assert assembler.push(packet(1, 0, 2, key)) is None
    assert assembler.push(packet(2, 0, 2, delta, key=False)) is None
    assert assembler.push(packet(2, 1, 2, delta, key=False)) is None
    assert assembler.push(packet(3, 0, 2, key)) is None
    result = assembler.push(packet(3, 1, 2, key))
    assert result is not None and result.frame_index == 3


def test_late_chunk_from_older_frame_does_not_replace_newer_pending_frame():
    assembler = Oar3Assembler()
    frame = b"K" * 1200
    assert assembler.push(packet(10, 0, 2, frame)) is None
    assert assembler.push(packet(9, 0, 2, frame)) is None
    result = assembler.push(packet(10, 1, 2, frame))
    assert result is not None and result.frame_index == 10


def test_rejects_corrupted_header_and_unsupported_codec():
    assembler = Oar3Assembler()
    valid = packet(1, 0, 1, b"a")
    assert assembler.push(b"garbage" + valid) is None
    assert assembler.push(packet(1, 0, 1, b"a", codec=2)) is None
    assert assembler.push(packet(1, 0, 2, b"a")) is None
    assert assembler.push(packet(1, 0, 1, b"a")) is not None


def test_sps_profile_and_binary_browser_frame():
    annex_b = b"\x00\x00\x00\x01\x67\x42\xc0\x1e\xaa"
    assert codec_from_sps(annex_b) == "avc1.42C01E"
    assert codec_from_sps(b"\x00\x00\x01\x65\x01") is None
    packet_bytes = pack_browser_frame(annex_b, True, 123_000_000)
    assert packet_bytes == b"\x01" + struct.pack(">Q", 123_000) + annex_b
