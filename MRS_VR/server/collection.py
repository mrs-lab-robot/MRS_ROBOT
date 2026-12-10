import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse


def collection_socket_path():
    runtime = os.environ.get('XDG_RUNTIME_DIR', f'/tmp/openflex-vr-{os.getuid()}')
    return Path(os.environ.get('OPENFLEX_VR_COLLECTION_SOCKET',
                               str(Path(runtime) / 'openflex-vr-collection.sock')))


async def desktop_request(payload):
    writer = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(str(collection_socket_path())), timeout=0.75)
        writer.write(json.dumps(payload).encode() + b'\n')
        await writer.drain()
        response = await asyncio.wait_for(reader.readline(), timeout=4)
        return json.loads(response)
    except (OSError, ValueError, asyncio.TimeoutError):
        return None
    finally:
        if writer:
            writer.close()
            await writer.wait_closed()


def create_collection_router():
    router = APIRouter()

    @router.get('/api/collection')
    async def collection_status():
        state = await desktop_request({'action': 'status'})
        return JSONResponse(state or {
            'phase': 'offline', 'revision': '', 'saved': 0, 'current': 0,
            'total': 0, 'elapsed_s': 0, 'duration_s': 0, 'actions': [],
            'message': '请在桌面打开采集页面并准备 VR 采集',
        }, headers={'Cache-Control': 'no-store'})

    @router.post('/api/collection')
    async def collection_command(request: Request):
        origin = request.headers.get('origin')
        if origin and urlsplit(origin).netloc != request.headers.get('host'):
            return JSONResponse({'error': '不允许跨站操作'}, status_code=403)
        try:
            payload = await request.json()
        except ValueError:
            return JSONResponse({'error': '无效的采集操作'}, status_code=400)
        if (not isinstance(payload, dict)
                or payload.get('action') not in {'start', 'save', 'redo', 'next', 'stop'}
                or not isinstance(payload.get('revision'), str)):
            return JSONResponse({'error': '无效的采集操作'}, status_code=400)
        result = await desktop_request(payload)
        if result is None:
            return JSONResponse({'error': '桌面采集连接中断，请查看桌面状态后再操作'}, status_code=503)
        return JSONResponse(result, status_code=200 if result.get('accepted') else 409)

    return router
