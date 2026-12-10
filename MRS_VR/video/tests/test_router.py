import asyncio
import struct

from MRS_VR.video.oar3 import AccessUnit
from MRS_VR.video.router import create_video_router, serve_video


class FakeStream:
    def __init__(self, frames):
        self.frames = iter(frames)
        self.opened = False
        self.closed = False

    async def open(self):
        self.opened = True

    async def next_frame(self):
        try:
            return next(self.frames)
        except StopIteration:
            await asyncio.Future()

    async def close(self):
        self.closed = True


class BrowserSocket:
    def __init__(self):
        self.sent = []
        self.disconnect = asyncio.Event()

    async def receive(self):
        await self.disconnect.wait()
        return {"type": "websocket.disconnect"}

    async def accept(self):
        self.accepted = True

    async def send_json(self, data):
        self.sent.append(data)

    async def send_bytes(self, data):
        self.sent.append(data)
        if sum(isinstance(item, bytes) for item in self.sent) == 2:
            self.disconnect.set()


def test_browser_receives_config_then_unmodified_h264_and_disconnect_closes_udp():
    async def exercise():
        key = b"\x00\x00\x00\x01\x67\x42\xc0\x1e\xaa\x00\x00\x01\x65\x99"
        delta = b"\x00\x00\x01\x41\x02"
        stream = FakeStream([
            AccessUnit(delta, 1, 1_000_000, 640, 360, False, "mono"),
            AccessUnit(key, 2, 2_000_000, 640, 360, True, "mono"),
            AccessUnit(delta, 3, 3_000_000, 640, 360, False, "mono"),
        ])
        browser = BrowserSocket()
        await asyncio.wait_for(serve_video(browser, stream), 1)
        assert browser.sent == [
            {"type": "config", "codec": "avc1.42C01E", "width": 640,
             "height": 360, "layout": "mono"},
            b"\x01" + struct.pack(">Q", 2000) + key,
            b"\x00" + struct.pack(">Q", 3000) + delta,
        ]
        assert stream.opened and stream.closed

    asyncio.run(exercise())


def test_video_router_uses_host_selected_by_server(monkeypatch):
    captured = []

    class ImmediateDisconnectStream:
        def __init__(self, host, port, on_frame=None):
            captured.append((host, port))

        async def open(self):
            pass

        async def next_frame(self):
            await asyncio.Future()

        async def close(self):
            pass

    import MRS_VR.video.router as module
    monkeypatch.setattr(module, "Oar3Stream", ImmediateDisconnectStream)
    router = create_video_router(host="192.0.2.44")
    socket = BrowserSocket()
    socket.disconnect.set()
    video_route = next(route for route in router.routes if route.path == "/video/{view}")
    asyncio.run(video_route.endpoint(socket, "main"))
    assert socket.accepted
    assert captured == [("192.0.2.44", 5600)]
