"""Immutable per-process experimental hand-eye profile (not a motion calibration)."""
from functools import lru_cache
import math
import os
from pathlib import Path

PROFILE_DIR = Path(__file__).resolve().parents[1] / "config" / "handeye"
PROFILES = {"A": "A_tsai.yaml", "B": "B_m3.yaml", "C": "C_m3r7.yaml",
            "D": "D_m3r8.yaml", "E": "E_m3_subset22.yaml"}
VARIANTS = dict(zip(PROFILES, ("tsai", "m3", "m3r7", "m3r8", "m3-subset22")))
CALIBRATION_ID = "ad5a988ab9640bfb949eaf53d3dbee8eab32de1c9e58eb24ce600e9c7d4c1cbc"
URDF_SHA256 = "558bae4165ebf44c2018ba25803cc28b0e1ee97ef73355cb744e63390d4fbf37"
MAP_SHA256 = "bbb18a6f7252a1c7c6e064c5963e84c18bd99e7ce7cb183da9016a4aa26321c7"
REQUIRED_JOINTS = frozenset(["openarmx_head_yaw_joint","openarmx_right_joint1","openarmx_right_joint4","openarmx_right_joint6","openarmx_right_joint7","openarmx_left_joint2","openarmx_left_joint3","openarmx_head_pitch_joint","openarmx_left_joint4","openarmx_right_joint3","br_wheel_joint","bl_wheel_joint","fr_steering_joint","openarmx_right_joint5","fl_steering_joint","fr_wheel_joint","openarmx_left_joint7","fl_wheel_joint","bl_steering_joint","openarmx_right_finger_joint1","openarmx_left_joint6","br_steering_joint","lift_joint","openarmx_left_finger_joint1","openarmx_right_joint2","openarmx_left_joint1","openarmx_left_joint5"])

def _require(condition, message):
    if not condition:
        raise ValueError(message)

def _number(value, limit):
    return type(value) in (int, float) and math.isfinite(value) and abs(value) <= limit

def _matrix(m):
    _require(isinstance(m, list) and len(m) == 16 and all(_number(x, 10) for x in m), "Invalid eye matrix")
    _require(all(abs(a-b) < 1e-8 for a,b in zip(m[12:], (0,0,0,1))), "Invalid homogeneous row")
    cols = [[m[4*i+j] for i in range(3)] for j in range(3)]
    for i in range(3):
        for j in range(3):
            _require(abs(sum(a*b for a,b in zip(cols[i],cols[j]))-(i==j)) < 1e-5, "Non-orthogonal eye rotation")
    a,b,c=cols
    det=a[0]*(b[1]*c[2]-b[2]*c[1])-a[1]*(b[0]*c[2]-b[2]*c[0])+a[2]*(b[0]*c[1]-b[1]*c[0])
    _require(abs(det-1)<1e-5, "Improper eye rotation")
    return m

@lru_cache(maxsize=5)
def load_preview_profile(profile_id):
    import yaml  # Optional in ordinary mode, required only by experimental YAML profiles.
    _require(profile_id in PROFILES, "Select hand-eye profile A, B, C, D or E")
    p = yaml.safe_load((PROFILE_DIR / PROFILES[profile_id]).read_text(encoding="utf-8"))
    _require(isinstance(p, dict) and p.get("profile_id")==profile_id, "Profile identity mismatch")
    _require(p.get("status")=="UNVALIDATED_STATIC_VISUAL_PREVIEW_ONLY", "Unexpected profile status")
    _require(p.get("urdf_sha256")==URDF_SHA256 and p.get("map_sha256")==MAP_SHA256, "URDF/map identity mismatch")
    r=p["registration"]
    _require(r.get("enabled") is True and r.get("experimentalPreview") is True and r.get("previewVariant")==VARIANTS[profile_id], "Invalid registration flags")
    _require(r.get("videoCalibrationId")==CALIBRATION_ID and r.get("headLink")=="head_yaw_link", "Wrong calibration/head link")
    _require(r.get("timestampClock")=="ros_system" and r.get("maxJointGapMs")==100, "Unexpected timestamp contract")
    _require(isinstance(r.get("requiredJoints"),list) and len(r["requiredJoints"])==len(REQUIRED_JOINTS) and set(r["requiredJoints"])==REQUIRED_JOINTS, "Joint contract mismatch")
    _require(_number(r.get("axisTiltDeg"),2) and _number(r.get("axisDisplacementMm"),25), "Axis correction out of preview bounds")
    l=_matrix(r["leftHeadFromRectifiedEyeGL"]); rr=_matrix(r["rightHeadFromRectifiedEyeGL"])
    _require(abs(math.sqrt(sum((l[i]-rr[i])**2 for i in (3,7,11)))-0.081379570)<1e-6, "Stereo baseline mismatch")
    _require(all(abs(l[i]-rr[i])<1e-5 for i in (0,1,2,4,5,6,8,9,10)), "Rectified eye orientation mismatch")
    _require(profile_id!="A" or (r["axisTiltDeg"]==0 and r["axisDisplacementMm"]==0), "Tsai must use nominal geometry")
    return p

def selected_preview_profile():
    return load_preview_profile(os.environ.get("OPENFLEX_HAND_EYE_PROFILE",""))

if __name__ == "__main__":
    p=selected_preview_profile()
    print("PROFILE", p["profile_id"], p["registration"]["previewVariant"], p["dev_metrics"])
