import asyncio
import socket
import struct

from MRS_VR.video.receiver import Oar3Stream
from MRS_VR.video.tests.test_oar3 import packet


def test_sends_hello_to_forwarder_and_receives_complete_access_unit():
    async def exercise():
        forwarder = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        forwarder.bind(("127.0.0.1", 0))
        forwarder.settimeout(1)
        stream = Oar3Stream("127.0.0.1", forwarder.getsockname()[1])
        await stream.open()
        hello, address = await asyncio.to_thread(forwarder.recvfrom, 256)
        assert hello == b"OARH\x01\x00\x00\x00"
        video = b"\x00\x00\x01\x67\x42\xc0\x1e" + b"A" * 1300
        forwarder.sendto(packet(11, 1, 2, video), address)
        forwarder.sendto(packet(11, 0, 2, video), address)
        frame = await asyncio.wait_for(stream.next_frame(), 1)
        assert frame.payload == video
        await stream.close()
        forwarder.close()

    asyncio.run(exercise())


def test_feedback_reports_receiver_counters():
    async def exercise():
        forwarder = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        forwarder.bind(("127.0.0.1", 0))
        forwarder.settimeout(1)
        stream = Oar3Stream("127.0.0.1", forwarder.getsockname()[1])
        await stream.open()
        _, address = await asyncio.to_thread(forwarder.recvfrom, 256)
        forwarder.sendto(packet(1, 0, 1, b"\x00\x00\x01\x65"), address)
        assert (await stream.next_frame()).keyframe
        await stream.send_feedback()
        feedback, _ = await asyncio.to_thread(forwarder.recvfrom, 256)
        assert feedback[:5] == b"OARF\x01"
        # A successful network receive is not proof that WebCodecs decoded the frame.
        assert struct.unpack_from(">IIII", feedback, 8) == (1, 0, 1, 0)
        await stream.close()
        forwarder.close()

    asyncio.run(exercise())
