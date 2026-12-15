"""Browser WebSocket transport for existing OAR3 H.264 streams."""

import asyncio
import os

from fastapi import APIRouter, WebSocket
from fastapi.responses import JSONResponse

from .oar3 import codec_from_sps, pack_browser_frame
from .receiver import Oar3Stream
from .timing import VideoTimingRecorder


PORTS = {"main": 5600, "left": 5601, "right": 5602, "stereo": 5603}


async def serve_video(websocket, stream, timing=None):
    """Stop the OARH client promptly when the browser disconnects."""
    await stream.open()
    receive_task = asyncio.create_task(websocket.receive())
    frame_task = asyncio.create_task(stream.next_frame())
    config = None
    try:
        while True:
            done, _ = await asyncio.wait((receive_task, frame_task), return_when=asyncio.FIRST_COMPLETED)
            if receive_task in done:
                event = receive_task.result()
                if event["type"] == "websocket.disconnect":
                    break
                receive_task = asyncio.create_task(websocket.receive())
            if frame_task not in done:
                continue
            frame = frame_task.result()
            observation = timing.take(frame) if timing else None
            frame_task = asyncio.create_task(stream.next_frame())
            codec = codec_from_sps(frame.payload) if frame.keyframe else None
            new_config = (codec, frame.width, frame.height, frame.layout)
            if frame.keyframe and codec is not None and new_config != config:
                if timing: timing.config_start(observation)
                try:
                    await websocket.send_json({"type": "config", "codec": codec,
                                               "width": frame.width, "height": frame.height,
                                               "layout": frame.layout})
                except BaseException as error:
                    if timing: timing.config_end(observation, error)
                    raise
                else:
                    if timing: timing.config_end(observation)
                config = new_config
            if config is None or (frame.width, frame.height, frame.layout) != config[1:]:
                if timing: timing.skipped(observation, "no-config-or-size-mismatch")
                continue
            packet = pack_browser_frame(frame.payload, frame.keyframe, frame.timestamp_ns)
            if timing: timing.sending(observation)
            try:
                await websocket.send_bytes(packet)
            except BaseException as error:
                if timing: timing.sent(observation, error)
                raise
            else:
                if timing: timing.sent(observation)
    finally:
        for task in (receive_task, frame_task):
            task.cancel()
        await asyncio.gather(receive_task, frame_task, return_exceptions=True)
        await stream.close()
        if timing: timing.close()


def create_video_router(*, host: str | None = None) -> APIRouter:
    recorder = VideoTimingRecorder()
    router = APIRouter(lifespan=recorder.lifespan)

    @router.get("/api/video-server-timing")
    async def server_timing(limit: int = 60):
        return JSONResponse(recorder.snapshot(max(1, min(limit, 600))), headers={"Cache-Control": "no-store"})
    video_host = host or os.environ.get("MRS_VR_VIDEO_HOST", "127.0.0.1")
    active_views = set()

    @router.websocket("/video/{view}")
    async def video_socket(websocket: WebSocket, view: str):
        if view not in PORTS:
            await websocket.close(code=1008)
            return
        headers = getattr(websocket, "headers", {})
        origin = headers.get("origin")
        if origin:
            scheme = "https" if websocket.url.scheme == "wss" else "http"
            if origin != f"{scheme}://{headers.get('host')}":
                await websocket.close(code=1008)
                return
        if view in active_views:
            await websocket.close(code=4409)
            return
        active_views.add(view)
        try:
            await websocket.accept()
            timing = recorder.connection(view)
            port = 5613 if view == 'stereo' and os.environ.get('OPENFLEX_HAND_EYE_PREVIEW') == '1' else PORTS[view]
            stream = Oar3Stream(video_host, port, on_frame=timing.assembled)
            await serve_video(websocket, stream, timing)
        finally:
            active_views.remove(view)

    return router
