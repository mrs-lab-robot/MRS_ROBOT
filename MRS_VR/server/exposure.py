"""Web controls for the head stereo camera's target brightness."""

import asyncio
from contextlib import asynccontextmanager
import json
import math
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse


def create_exposure_router(ros_python):
    lock = asyncio.Lock()
    process = None

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            if process is not None and process.returncode is None:
                process.terminate()
                await process.wait()

    router = APIRouter(lifespan=lifespan)

    async def request_exposure(settings=None):
        nonlocal process
        async with lock:
            try:
                if process is None or process.returncode is not None:
                    process = await asyncio.create_subprocess_exec(
                        ros_python, '-u', str(Path(__file__).with_name('ros_exposure.py')), '--serve',
                        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
                process.stdin.write(json.dumps(settings or {}).encode() + b'\n')
                await process.stdin.drain()
                result = json.loads(await asyncio.wait_for(process.stdout.readline(), timeout=12))
            except (asyncio.TimeoutError, ValueError, OSError):
                if process is not None and process.returncode is None:
                    process.kill()
                    await process.wait()
                process = None
                result = {'error': '曝光控制连接中断，请检查头部相机'}
        return JSONResponse(result, status_code=(400 if result.get('invalid') else 503) if 'error' in result else 200,
                            headers={'Cache-Control': 'no-store'})

    @router.get('/api/head-exposure')
    async def exposure_status():
        return await request_exposure()

    @router.post('/api/head-exposure')
    async def exposure_command(request: Request):
        origin = request.headers.get('origin')
        if origin and urlsplit(origin).netloc != request.headers.get('host'):
            return JSONResponse({'error': '不允许跨站操作'}, status_code=403)
        try:
            payload = await request.json()
        except ValueError:
            return JSONResponse({'error': '无效的亮度目标'}, status_code=400)
        ranges = {'target_luma': (40,160), 'fixed_exposure_ms': (0.1,1000),
                  'min_exposure_ms': (0.1,1000), 'max_exposure_ms': (0.1,1000),
                  'update_interval': (0.1,2.0), 'exposure_step_ms': (0.1,2.0)}
        if not isinstance(payload, dict) or not payload or set(payload) - (set(ranges) | {'mode'}):
            return JSONResponse({'error':'无效的曝光设置'},status_code=400)
        if 'mode' in payload and payload['mode'] not in ('auto','fixed'):
            return JSONResponse({'error':'曝光模式须为自动或固定'},status_code=400)
        for key, value in payload.items():
            if key == 'mode':
                continue
            low, high = ranges[key]
            if (isinstance(value,bool) or not isinstance(value,(int,float))
                    or not math.isfinite(value) or not low <= value <= high
                    or (key.endswith('_ms') and abs(value*10-round(value*10)) > 1e-6)):
                return JSONResponse({'error':'曝光参数超出范围或精度'},status_code=400)
        return await request_exposure(payload)

    return router
