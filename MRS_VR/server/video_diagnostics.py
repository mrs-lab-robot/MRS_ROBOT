"""Isolated timing collector. No camera or robot-control endpoints."""
import argparse
from collections import deque
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

ROOT = Path(__file__).resolve().parents[1]


def create_app(output=None, web_port=4443):
    app = FastAPI()
    latest = {}
    history = deque(maxlen=120)
    logger = logging.getLogger(f'video_timing.{id(app)}')
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if output is not None:
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=10_000_000, backupCount=1)
        handler.setFormatter(logging.Formatter('%(message)s'))
        logger.addHandler(handler)

    @app.middleware('http')
    async def same_host(request, call_next):
        origin = request.headers.get('origin')
        if origin:
            parsed = urlsplit(origin)
            if (parsed.scheme != 'https' or parsed.hostname != request.url.hostname
                    or parsed.port not in (web_port, request.url.port)):
                return Response(status_code=403)
        response = Response(status_code=204) if request.method == 'OPTIONS' else await call_next(request)
        if origin:
            response.headers['Access-Control-Allow-Origin'] = origin
            response.headers['Vary'] = 'Origin'
            response.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
            response.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/clock')
    async def clock():
        received = time.time_ns() / 1e6
        return {'receiveMs': received, 'sendMs': time.time_ns() / 1e6}

    @app.post('/samples')
    async def samples(request: Request):
        raw = await request.body()
        if len(raw) > 262144:
            return Response(status_code=413)
        try:
            value = json.loads(raw)
            client = value['clientId']
            if (not re.fullmatch(r'[0-9]+-[0-9]+', client) or len(value['samples']) > 360
                    or value['mode'] not in ('panel', 'immersive', 'unknown')):
                raise ValueError()
            # Reject NaN/Infinity; record only client-generated numeric telemetry.
            json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (ValueError, TypeError, KeyError):
            return Response(status_code=400)
        value['serverReceivedMs'] = time.time_ns() / 1e6
        if client not in latest and len(latest) >= 4:
            del latest[next(iter(latest))]
        latest[client] = value
        history.append(value)
        if logger.handlers:
            logger.info(json.dumps(value, ensure_ascii=False, allow_nan=False))
        probe = 'normal'
        probe_path = ROOT / '.runtime/xr-probe.json'
        try:
            if json.loads(probe_path.read_text()).get('mode') == 'hold-video-textures':
                probe = 'hold-video-textures'
        except (OSError, ValueError, AttributeError):
            pass
        return {'ok': True, 'xrProbe': probe}

    @app.get('/samples')
    async def read_samples():
        return {'serverNowMs': time.time_ns() / 1e6, 'clients': list(latest.values())}

    @app.get('/history')
    async def read_history():
        return {'batches': list(history)}

    @app.get('/', response_class=HTMLResponse)
    async def dashboard():
        return (ROOT / 'webxr/public/video-diagnostics.html').read_text()

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--port', type=int, default=4444)
    parser.add_argument('--web-port', type=int, default=4443)
    parser.add_argument('--cert', required=True)
    parser.add_argument('--key', required=True)
    parser.add_argument('--output', default=str(ROOT / '.runtime/video-diagnostics.jsonl'))
    args = parser.parse_args()
    import uvicorn
    uvicorn.run(create_app(args.output, args.web_port), host=args.host, port=args.port,
                ssl_certfile=args.cert, ssl_keyfile=args.key, access_log=False)


if __name__ == '__main__':
    main()
