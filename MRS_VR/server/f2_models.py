"""Serve the cached display-only GLBs prepared from the running robot_description."""
import json
from pathlib import Path
import re

CACHE = Path(__file__).resolve().parents[1] / ".runtime" / "f2-models"
ASSETS = ("openflex-robot-immersive.glb", "openflex-gripper-immersive.glb")


def active_manifest():
    try:
        manifest = json.loads((CACHE / "active.json").read_text())
        model_id = manifest["model_id"]
        if (not isinstance(model_id, str) or not re.fullmatch(r"[a-f0-9]{64}", model_id)
                or manifest.get("source") != "robot_description"
                or manifest.get("base_spacing_mm") != 150
                or not all((CACHE / model_id / name).is_file() for name in ASSETS)):
            return None
        return manifest
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def create_f2_model_router():
    from fastapi import APIRouter, HTTPException
    from fastapi.responses import FileResponse, JSONResponse
    router = APIRouter()

    @router.get("/api/vr-f2-model")
    async def model_status():
        manifest = active_manifest()
        return JSONResponse(
            {"ready": True, **manifest} if manifest else {
                "ready": False, "detail": "Run scripts/prepare-vr-f2-models.sh on the robot"},
            headers={"Cache-Control": "no-store"})

    @router.api_route("/api/vr-f2-model/{model_id}/{asset}", methods=["GET", "HEAD"])
    async def model_asset(model_id: str, asset: str):
        manifest = active_manifest()
        if not manifest or model_id != manifest["model_id"] or asset not in ASSETS:
            raise HTTPException(status_code=404, detail="F2 runtime model not available")
        return FileResponse(CACHE / model_id / asset, media_type="model/gltf-binary",
                            headers={"Cache-Control": "public, max-age=31536000, immutable"})

    return router
