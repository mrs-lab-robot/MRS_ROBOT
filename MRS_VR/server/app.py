"""HTTPS/WebSocket entry point for the OpenFlex WebXR interface."""

import argparse
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

from video.router import create_video_router

from .protocol import LegacyUdpTranslator
from .model_alignment import AlignmentSession
from .feedback import JointFeedback, create_feedback_router
from .f2_models import create_f2_model_router
from .tf_pose import ArmTfFeedback
from .collection import create_collection_router
from .exposure import create_exposure_router
from .fisheye import create_fisheye_router


ROOT = Path(__file__).resolve().parents[1]
ROS_PYTHON = str(Path(sys.base_prefix) / "bin" / f"python{sys.version_info.major}")


def create_app(*, udp_host="127.0.0.1", udp_port=5100, frame_timeout=0.4,
               web_root=None, video_host=None, joint_state_topic=None,
               ros_python=None):
    """Serve a single active XR controller and forward its packets to the ROS bridge."""
    endpoint = (udp_host, udp_port)
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    owner_lock = asyncio.Lock()
    owner = {"connected": False}
    feedback = JointFeedback(joint_state_topic)
    tf_feedback = ArmTfFeedback(joint_state_topic, ros_python or ROS_PYTHON)
    alignment_owner = {"session": None}

    @asynccontextmanager
    async def lifespan(_app):
        reader = (asyncio.create_task(feedback.read_ros(ros_python or ROS_PYTHON))
                  if joint_state_topic else None)
        try:
            yield
        finally:
            if reader:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
            await tf_feedback.close()
            udp.close()

    app = FastAPI(lifespan=lifespan)
    app.include_router(create_video_router(host=video_host))
    app.include_router(create_feedback_router(feedback, tf_feedback, lambda: alignment_owner["session"]))
    app.include_router(create_f2_model_router())
    app.include_router(create_collection_router())
    app.include_router(create_exposure_router(ros_python or ROS_PYTHON))
    app.include_router(create_fisheye_router(ros_python or ROS_PYTHON))
    app.state.joint_feedback = feedback

    def forward(datagrams):
        for datagram in datagrams:
            udp.sendto(datagram.encode("ascii"), endpoint)

    @app.websocket("/ws")
    async def xr_socket(websocket: WebSocket):
        origin = websocket.headers.get("origin")
        if origin and urlsplit(origin).netloc != websocket.headers.get("host"):
            await websocket.close(code=1008)
            return
        async with owner_lock:
            busy = owner["connected"]
            if not busy:
                owner["connected"] = True
        await websocket.accept()
        if busy:
            await websocket.send_json({"type": "deny", "data": {"reason": "Another XR client is controlling the robot"}})
            await websocket.close(code=4409)
            return

        translator = LegacyUdpTranslator()
        alignment = AlignmentSession()
        last_xr_frame = time.monotonic()
        arms_need_neutral = True
        try:
            alignment.restore_applied()
            alignment_owner["session"] = alignment
            config = {"input_mode": "controller"}
            if alignment.applied:
                config["alignment_applied"] = alignment.applied
            await websocket.send_json({"type": "config", "data": config})
            while True:
                remaining = last_xr_frame + frame_timeout - time.monotonic()
                if remaining <= 0:
                    arms_need_neutral = True
                    forward(translator.release())
                    remaining = frame_timeout
                try:
                    raw = await asyncio.wait_for(websocket.receive_text(), timeout=remaining)
                except asyncio.TimeoutError:
                    arms_need_neutral = True
                    forward(translator.release())
                    continue
                if time.monotonic() - last_xr_frame > frame_timeout:
                    arms_need_neutral = True
                    forward(translator.release())
                try:
                    message = json.loads(raw)
                except (ValueError, TypeError):
                    continue
                if isinstance(message, dict) and message.get("type") == "xr_state":
                    last_xr_frame = time.monotonic()
                if isinstance(message, dict) and message.get("type") == "model_alignment":
                    # Every edit/transition releases motion, then requires fresh neutral input.
                    arms_need_neutral = True
                    forward(translator.release())
                    error = None
                    try:
                        data = message.get("data")
                        if (isinstance(data, dict) and data.get("action") == "live_arms"
                                and data.get("enabled") is True and tf_feedback.current() is None):
                            raise ValueError("Live arms require fresh F1/F2 TF")
                        alignment.command(data)
                    except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
                        error = str(exc)
                        alignment.live_arms = False
                    await websocket.send_json({"type": "model_alignment", "data": alignment.reply(error)})
                    continue
                if alignment.active:
                    # Keep the static comparison interlock unless explicitly enabled
                    # by this session. The server independently enforces arm-only
                    # input and requires fresh TF plus both tracked controllers.
                    controllers = translator.alignment_controllers(message)
                    if not alignment.live_arms or tf_feedback.current() is None or controllers is None:
                        arms_need_neutral = True
                        forward(translator.release())
                    elif arms_need_neutral:
                        if translator.alignment_neutral(controllers):
                            arms_need_neutral = False
                    else:
                        forward(translator.process_alignment_arms(controllers))
                    continue
                forward(translator.process(message))
                if isinstance(message, dict) and message.get("type") == "vr_config":
                    await websocket.send_json({"type": "vr_config_status", "data": {
                        "pose_mode": translator.pose_mode,
                        "accepted": translator.config_accepted,
                    }})
        except WebSocketDisconnect:
            pass
        finally:
            alignment_owner["session"] = None
            forward(translator.release())
            async with owner_lock:
                owner["connected"] = False

    frontend = Path(web_root) if web_root is not None else ROOT / "webxr" / "out"
    if frontend.is_dir():
        app.mount("/", StaticFiles(directory=str(frontend), html=True), name="webxr")
    else:
        @app.get("/")
        async def missing_frontend():
            return PlainTextResponse("Build the WebXR frontend before launching MRS_VR.", status_code=503)

    return app


def _local_certificates(cert_path, key_path):
    if cert_path and key_path:
        return cert_path, key_path
    if cert_path or key_path:
        raise ValueError("Both --cert and --key must be specified together")
    runtime = ROOT / ".runtime"
    runtime.mkdir(mode=0o700, exist_ok=True)
    cert = runtime / "cert.pem"
    key = runtime / "key.pem"
    if not (cert.is_file() and key.is_file()):
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
             "-days", "30", "-keyout", str(key), "-out", str(cert),
             "-subj", "/CN=localhost",
             "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        key.chmod(0o600)
    return str(cert), str(key)


def main():
    parser = argparse.ArgumentParser(description="OpenFlex WebXR to legacy UDP bridge")
    parser.add_argument("--host", default="0.0.0.0", help="HTTPS listen address")
    parser.add_argument("--port", type=int, default=4443, help="HTTPS listen port")
    parser.add_argument("--udp-host", default="127.0.0.1", help="ROS bridge address")
    parser.add_argument("--udp-port", type=int, default=5100, help="ROS bridge UDP port")
    parser.add_argument("--video-host", help="Existing VR video forwarder address")
    parser.add_argument("--joint-state-topic", default="/joint_states", help="Measured ROS JointState topic")
    parser.add_argument("--ros-python", default=ROS_PYTHON, help="Python executable with ROS 2 message packages")
    parser.add_argument("--cert", help="TLS certificate (PEM)")
    parser.add_argument("--key", help="TLS private key (PEM)")
    args = parser.parse_args()

    import uvicorn

    cert, key = _local_certificates(args.cert, args.key)
    uvicorn.run(
        create_app(udp_host=args.udp_host, udp_port=args.udp_port,
                   video_host=args.video_host, joint_state_topic=args.joint_state_topic,
                   ros_python=args.ros_python),
        host=args.host, port=args.port, ssl_certfile=cert, ssl_keyfile=key,
    )


if __name__ == "__main__":
    main()
