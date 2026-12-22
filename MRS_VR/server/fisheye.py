"""Read and atomically update the robot's head-video lens parameters."""

import asyncio
from contextlib import asynccontextmanager
import json
import hashlib
import subprocess
from functools import lru_cache
import math
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from .calibration_config import selected_calibration
from .head_display import load_head_display_config, load_head_immersive_config, IMMERSIVE_CONFIG_PATH


@lru_cache(maxsize=2)
def calibrated_validity_png(ros_python, path, sha256, calibration_id):
    """Use the exact calibrated remap, not video brightness, to find missing rays."""
    if hashlib.sha256(Path(path).read_bytes()).hexdigest() != sha256:
        raise ValueError("Calibration map SHA256 mismatch")
    # OpenCV is installed in the system/ROS Python used for calibration,
    # not necessarily the isolated WebXR venv. Encode one cached SBS mask.
    script = """
import cv2
import numpy as np
import sys
fs = cv2.FileStorage(sys.argv[1], cv2.FILE_STORAGE_READ)
if not fs.isOpened() or fs.getNode('calibration_sha256').string() != sys.argv[2]:
    raise ValueError('Invalid calibration map')
x = fs.getNode('map_x').mat()
y = fs.getNode('map_y').mat()
w = int(fs.getNode('input_width').real())
h = int(fs.getNode('input_height').real())
fs.release()
valid = np.isfinite(x) & np.isfinite(y) & (x >= 0) & (y >= 0) & (x < w - 1) & (y < h - 1)
ok, png = cv2.imencode('.png', valid.astype(np.uint8) * 255)
if not ok:
    raise ValueError('Failed to encode validity mask')
sys.stdout.buffer.write(png.tobytes())
"""
    return subprocess.run([ros_python, "-c", script, path, calibration_id],
                          check=True, capture_output=True, timeout=30).stdout


def validate_settings(payload):
    if not isinstance(payload, dict) or not payload:
        raise ValueError('鱼眼参数不能为空')
    allowed = {'projection', 'fovDeg', 'swapEyes', 'flipY', 'left', 'right'}
    if set(payload) - allowed:
        raise ValueError('包含未知鱼眼参数')
    if 'projection' in payload and payload['projection'] not in ('equidistant', 'equisolid'):
        raise ValueError('不支持的鱼眼投影模型')
    for key in ('swapEyes', 'flipY'):
        if key in payload and not isinstance(payload[key], bool):
            raise ValueError('左右眼交换和垂直翻转必须为开关值')

    def number(value, low, high):
        return (not isinstance(value, bool) and isinstance(value, (int, float))
                and math.isfinite(value) and low <= value <= high)

    if 'fovDeg' in payload and not number(payload['fovDeg'], 60, 180):
        raise ValueError('镜头视场须在 60～180 度内')
    ranges = {'centerX': (0, 1), 'centerY': (0, 1),
              'radius': (0.1, 1), 'verticalScale': (0.5, 2)}
    for side in ('left', 'right'):
        if side not in payload:
            continue
        eye = payload[side]
        if not isinstance(eye, dict) or not eye or set(eye) - set(ranges):
            raise ValueError('无效的左右镜头参数')
        if any(not number(value, *ranges[key]) for key, value in eye.items()):
            raise ValueError('镜头圆心、尺度或纵向比例超出范围')


def create_fisheye_router(ros_python):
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

    async def request_settings(settings=None):
        nonlocal process
        async with lock:
            try:
                if process is None or process.returncode is not None:
                    process = await asyncio.create_subprocess_exec(
                        ros_python, '-u', str(Path(__file__).with_name('ros_fisheye.py')),
                        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
                process.stdin.write(json.dumps(settings or {}).encode() + b'\n')
                await process.stdin.drain()
                result = json.loads(await asyncio.wait_for(process.stdout.readline(), timeout=12))
            except (asyncio.TimeoutError, ValueError, OSError):
                if process is not None and process.returncode is None:
                    process.kill()
                    await process.wait()
                process = None
                result = {'error': '鱼眼调参连接中断，请检查头部图传'}
        status = (400 if result.get('invalid') else 503) if 'error' in result else 200
        return JSONResponse(result, status_code=status, headers={'Cache-Control': 'no-store'})

    @router.get('/api/head-fisheye')
    async def fisheye_status():
        return await request_settings()

    @router.get('/api/head-display-config')
    async def head_display_config():
        config = load_head_display_config()
        validate_settings(config['lens'])
        return JSONResponse(config, headers={'Cache-Control': 'no-store'})

    @router.get('/api/head-immersive-config')
    async def head_immersive_config():
        config = load_head_immersive_config()
        if 'calibration' in config:
            response = await request_settings()
            producer = json.loads(response.body)
            ready = producer.get('calibrationId') == config['registration']['videoCalibrationId']
            config['calibration']['videoReady'] = ready
            config['registration']['enabled'] = ready
        return JSONResponse(config, headers={'Cache-Control': 'no-store'})

    @router.get('/api/head-immersive-validity.png')
    async def immersive_validity(calibration_id: str):
        try:
            selected = selected_calibration()
            if selected is None:
                raise ValueError("No selected calibration")
            config, path = selected
            if config["registration"]["videoCalibrationId"] != calibration_id:
                raise ValueError("Calibration changed; refresh WebXR")
            png = await asyncio.to_thread(calibrated_validity_png, ros_python, str(path),
                                          config["maps"]["equirectangular"]["sha256"], calibration_id)
            return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})
        except (ValueError, OSError, subprocess.SubprocessError, KeyError):
            return JSONResponse({"error": "Calibration validity mask unavailable"}, status_code=404)

    @router.patch('/api/head-immersive-config')
    async def update_immersive_scale(request: Request):
        try:
            payload = await request.json()
        except ValueError:
            return JSONResponse({'error': '请输入有效的缩放数值'}, status_code=400)
        value = payload.get('imageScale') if isinstance(payload, dict) else None
        if (not isinstance(payload, dict) or set(payload) != {'imageScale'}
                or isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or not 0.1 <= value <= 4):
            return JSONResponse({'error': '缩放须为 0.1～4 之间的数值'}, status_code=400)
        # Persist only the base display settings, never the selected calibration.
        config = json.loads(IMMERSIVE_CONFIG_PATH.read_text(encoding='utf-8'))
        config['imageScale'] = float(value)
        temporary = IMMERSIVE_CONFIG_PATH.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(config, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        temporary.replace(IMMERSIVE_CONFIG_PATH)
        return await head_immersive_config()

    return router
