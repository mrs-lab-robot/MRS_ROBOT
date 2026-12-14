#!/usr/bin/env python3
"""Opt-in immersive stereo refinement. Offline only; never commands hardware.

The original calibration and validation files are not overwritten. The candidate
session can be handed to the existing hand-eye tool only after numeric checks.
"""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np
from scipy.optimize import least_squares
from scipy.sparse import lil_matrix

import head_fisheye_calibration as f

PROFILE = "immersive-equirectangular-v1"
# Angular budgets derived conservatively from the old 0.5 / 1 px budgets
# near the center of the 110.07-degree, 1920-wide perspective camera.
LIMITS = dict(minimum_pairs=20, median_epipolar_deg=0.04,
              p95_epipolar_deg=0.08, p95_crossview_rms_px=1.0,
              minimum_visible_corners=20, minimum_sphere_pairs=10)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def norm_rows(v):
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def radial(theta, d):
    k = np.asarray(d).ravel()
    q = theta * theta
    return theta * (1 + q * (k[0] + q * (k[1] + q * (k[2] + q * k[3]))))


def monotonic(d):
    k = np.asarray(d).ravel()
    # Check the derivative polynomial on the entire forward hemisphere,
    # including its stationary points rather than only a coarse sample.
    p = np.array([9*k[3], 7*k[2], 5*k[1], 3*k[0], 1.])
    end = (np.pi/2)**2
    roots = np.roots(np.polyder(p))
    q = [0., end] + [float(r.real) for r in roots
                     if abs(r.imag) < 1e-9 and 0 < r.real < end]
    return bool(np.min(np.polyval(p, q)) > 1e-6)


def rays(points, k, d):
    """Invert the actual fisheye polynomial; no pinhole clipping of theta_d."""
    if not monotonic(d):
        raise ValueError("Nonmonotonic fisheye polynomial")
    p = np.asarray(points).reshape(-1, 2)
    xy = (p - [k[0, 2], k[1, 2]]) / [k[0, 0], k[1, 1]]
    rho = np.linalg.norm(xy, axis=1)
    if not np.isfinite(rho).all() or np.any(rho >= radial(np.pi/2, d)):
        raise ValueError("Corner outside invertible forward fisheye hemisphere")
    lo, hi = np.zeros_like(rho), np.full_like(rho, np.pi/2)
    for _ in range(45):
        mid = (lo + hi)/2
        lower = radial(mid, d) < rho
        lo, hi = np.where(lower, mid, lo), np.where(lower, hi, mid)
    theta = (lo + hi)/2
    direction = xy / np.maximum(rho[:, None], 1e-15)
    return np.column_stack([direction*np.sin(theta[:, None]), np.cos(theta)])


def project(obj, pose, k, d):
    return cv2.fisheye.projectPoints(
        obj, pose[:3].reshape(3, 1), pose[3:].reshape(3, 1), k, d
    )[0].reshape(-1, 2)


def depth(obj, pose):
    return (obj.reshape(-1, 3) @ cv2.Rodrigues(pose[:3])[0].T + pose[3:])[:, 2]


def transform_pose(pose, r, t):
    return np.r_[cv2.Rodrigues(r @ cv2.Rodrigues(pose[:3])[0])[0].ravel(),
                 r @ pose[3:] + np.asarray(t).ravel()]


def estimate_pose(obj, points, k, d):
    obs = points.reshape(-1, 2)
    unit = rays(obs, k, d)
    xy = np.ascontiguousarray((unit[:, :2]/unit[:, 2:]).reshape(-1, 1, 2))
    xyz = np.ascontiguousarray(obj.reshape(-1, 3))
    initial = []
    for flag in (cv2.SOLVEPNP_ITERATIVE, cv2.SOLVEPNP_IPPE):
        try:
            ret = cv2.solvePnPGeneric(xyz, xy, np.eye(3), None, flags=flag)
            initial.extend(np.r_[rv.ravel(), tv.ravel()] for rv, tv in zip(ret[1], ret[2]))
        except cv2.error:
            continue
    best = None
    for x in initial:
        if not np.isfinite(x).all() or np.min(depth(obj, x)) <= 0:
            continue
        fit = least_squares(lambda v: (project(obj, v, k, d)-obs).ravel(),
                            x, method="lm", max_nfev=500)
        if not fit.success or np.min(depth(obj, fit.x)) <= 0:
            continue
        err = f.rms_points(project(obj, fit.x, k, d), obs)
        if np.isfinite(err) and (best is None or err < best[0]):
            best = err, fit.x
    if best is None:
        raise ValueError("No converged positive-depth board pose")
    return best


def pack_camera(k, d):
    return np.r_[np.log([k[0, 0], k[1, 1]]), k[0, 2]/1000, k[1, 2]/1000,
                 np.asarray(d).ravel()]


def unpack_camera(x):
    fx, fy = np.exp(x[:2])
    return np.array([[fx, 0., x[2]*1000], [0., fy, x[3]*1000], [0., 0., 1.]]), x[4:8].reshape(4, 1)


def unpack(x):
    k1, d1 = unpack_camera(x[:8])
    k2, d2 = unpack_camera(x[8:16])
    return k1, d1, k2, d2, cv2.Rodrigues(x[16:19])[0], x[19:22]


def fit_stereo(obj, pairs, m, max_nfev):
    poses = [estimate_pose(obj, p[1], m["K1"], m["D1"])[1] for p in pairs]
    x0 = np.r_[pack_camera(m["K1"], m["D1"]), pack_camera(m["K2"], m["D2"]),
               cv2.Rodrigues(m["R"])[0].ravel(), m["T"].ravel(), np.ravel(poses)]
    n = obj.shape[1]
    observed = [(p[1].reshape(-1, 2), p[2].reshape(-1, 2)) for p in pairs]
    stride = 4*n
    sparsity = lil_matrix((len(pairs)*stride, len(x0)), dtype=np.int8)
    for i in range(len(pairs)):
        start = i*stride
        sparsity[start:start+2*n, :8] = 1
        sparsity[start+2*n:start+stride, 8:22] = 1
        sparsity[start:start+stride, 22+6*i:28+6*i] = 1

    def residual(x):
        k1, d1, k2, d2, r, t = unpack(x)
        errors = []
        for i, (left, right) in enumerate(observed):
            p = x[22+6*i:28+6*i]
            rp = transform_pose(p, r, t)
            errors.extend([(project(obj, p, k1, d1)-left).ravel(),
                           (project(obj, rp, k2, d2)-right).ravel()])
        return np.concatenate(errors)

    # Obtain a fair fixed-camera baseline by refining only each joint board pose.
    k1, d1, k2, d2, r, t = unpack(x0)
    for i, (left, right) in enumerate(observed):
        sl = slice(22+6*i, 28+6*i)
        def local(p):
            return np.r_[(project(obj,p,k1,d1)-left).ravel(),
                         (project(obj,transform_pose(p,r,t),k2,d2)-right).ravel()]
        q = least_squares(local, x0[sl], method="lm", max_nfev=300)
        if q.success and np.min(depth(obj,q.x)) > 0 and np.min(depth(obj,transform_pose(q.x,r,t))) > 0:
            x0[sl] = q.x
    initial_rms = float(np.sqrt(np.mean(residual(x0)**2)*2))
    # Bound intrinsics to a broad physical neighborhood; reject nonmonotonic
    # solutions and invalid depths after convergence rather than silently clipping.
    lo, hi = np.full_like(x0, -np.inf), np.full_like(x0, np.inf)
    for i in (0, 8):
        lo[i:i+2], hi[i:i+2] = x0[i:i+2]-np.log(2), x0[i:i+2]+np.log(2)
        lo[i+2:i+4], hi[i+2:i+4] = x0[i+2:i+4]-.3, x0[i+2:i+4]+.3
    print("Fixed-camera baseline RMS:", initial_rms, flush=True)
    result = least_squares(residual, x0, jac_sparsity=sparsity.tocsr(),
                           bounds=(lo, hi), x_scale="jac", method="trf",
                           tr_solver="lsmr", max_nfev=max_nfev,
                           ftol=1e-7, xtol=1e-7, gtol=1e-7, verbose=2)
    if not result.success:
        raise ValueError("Joint optimization did not converge: " + result.message)
    k1, d1, k2, d2, r, t = unpack(result.x)
    if not np.isfinite(result.x).all() or not monotonic(d1) or not monotonic(d2):
        raise ValueError("Refined model is nonfinite or nonmonotonic")
    for i in range(len(pairs)):
        p = result.x[22+6*i:28+6*i]
        if np.min(depth(obj,p)) <= 0 or np.min(depth(obj,transform_pose(p,r,t))) <= 0:
            raise ValueError("Invalid optimized board depth")
    final_rms = float(np.sqrt(np.mean(residual(result.x)**2)*2))
    if final_rms > initial_rms + 1e-8:
        raise ValueError("Refinement worsened training reprojection RMS")
    return result.x, initial_rms, final_rms


def rectification(m, config):
    size = tuple(config["output"]["eye_size"])
    src = (config["camera"]["sbs_size"][0]//2, config["camera"]["sbs_size"][1])
    r1, r2, _, _, _ = cv2.fisheye.stereoRectify(
        m["K1"], m["D1"], m["K2"], m["D2"], src, m["R"], m["T"],
        flags=cv2.fisheye.CALIB_ZERO_DISPARITY, newImageSize=size)
    w,h = size
    focal = w/(2*np.tan(np.deg2rad(config["output"]["perspective_horizontal_fov_deg"])/2))
    tx = float((r2 @ m["T"])[0,0])
    if abs(tx) < 1e-6 or np.linalg.norm((r2 @ m["T"])[1:]) > abs(tx)*.01:
        raise ValueError("Expected horizontal rectified baseline")
    p1 = np.array([[focal,0.,(w-1)/2,0.],[0.,focal,(h-1)/2,0.],[0.,0.,1.,0.]])
    p2 = p1.copy()
    p2[0,3] = focal*tx
    q = np.array([[1.,0.,0.,-p1[0,2]],[0.,1.,0.,-p1[1,2]],
                  [0.,0.,0.,focal],[0.,0.,-1/tx,0.]])
    m.update(R1=r1,R2=r2,P1=p1,P2=p2,Q=q)


def sphere_coordinates(unit, rect, fov, size):
    q = unit @ rect.T
    lon = np.arctan2(q[:,0],q[:,2])
    lat = np.arcsin(np.clip(-q[:,1],-1,1))
    hf,vf = np.deg2rad(fov)
    w,h = size
    uv = np.column_stack([(lon/hf+.5)*w-.5,(.5-lat/vf)*h-.5])
    visible = (q[:,2] > 0) & (uv[:,0]>=0) & (uv[:,0]<w-1) & (uv[:,1]>=0) & (uv[:,1]<h-1)
    return uv, visible


def epipolar(left, right, r, t):
    # Symmetric angular distance to the epipolar planes, in degrees.
    t = np.asarray(t).ravel()
    nr = np.cross(t, left @ r.T)
    nl = np.cross(-r.T @ t, right @ r)
    a,b = np.linalg.norm(nr,axis=1),np.linalg.norm(nl,axis=1)
    if np.any(a < 1e-8) or np.any(b < 1e-8):
        raise ValueError("Degenerate epipolar ray")
    er = np.abs(np.sum(right*nr,axis=1))/a
    el = np.abs(np.sum(left*nl,axis=1))/b
    return np.rad2deg(np.arcsin(np.clip(np.maximum(er,el),0,1)))


def evaluate(path, split, cal, m):
    cfg = cal["config"]
    obj = f.object_points(cfg)
    pairs, rejected = f.load_pairs(path, split, cfg)
    if split == "train":
        ids = set(cal["training_ids"])
        pairs = [p for p in pairs if p[0]["id"] in ids]
        if len(pairs) != len(ids):
            raise ValueError("Training IDs changed")
    fov = cfg["output"]["equirectangular_fov_deg"]
    size = cfg["output"]["eye_size"]
    r,t = m["R"],m["T"]
    rows, angular, sphere_angles, cross = [], [], [], []
    for rec, left, right in pairs:
        le, lp = estimate_pose(obj,left,m["K1"],m["D1"])
        re, rp = estimate_pose(obj,right,m["K2"],m["D2"])
        predict_r = transform_pose(lp,r,t)
        predict_l = transform_pose(rp,r.T,-r.T@t)
        if min(np.min(depth(obj,predict_r)),np.min(depth(obj,predict_l))) <= 0:
            raise ValueError("Cross-view prediction behind camera: "+rec["id"])
        lr = f.rms_points(project(obj,predict_r,m["K2"],m["D2"]),right)
        rl = f.rms_points(project(obj,predict_l,m["K1"],m["D1"]),left)
        a = rays(left,m["K1"],m["D1"])
        b = rays(right,m["K2"],m["D2"])
        e = epipolar(a,b,r,t)
        _, va = sphere_coordinates(a,m["R1"],fov,size)
        _, vb = sphere_coordinates(b,m["R2"],fov,size)
        # Export maps require a full bilinear source footprint.
        sw,sh = cfg["camera"]["sbs_size"][0]//2,cfg["camera"]["sbs_size"][1]
        for points,v in ((left,va),(right,vb)):
            p = points.reshape(-1,2)
            v &= (p[:,0]>=0)&(p[:,0]<sw-1)&(p[:,1]>=0)&(p[:,1]<sh-1)
        common = va & vb
        angular.extend(e.tolist())
        sphere_angles.extend(e[common].tolist())
        cross.append(max(lr,rl))
        row = dict(id=rec["id"],visible_corners=int(common.sum()),total_corners=len(e),
                   left_rms_px=le,right_rms_px=re,left_to_right_rms_px=lr,
                   right_to_left_rms_px=rl,p95_epipolar_deg=float(np.percentile(e,95)))
        rows.append(row)
        print(json.dumps(row),flush=True)
    if not rows:
        raise ValueError("No usable pairs")
    med,p95 = float(np.median(angular)),float(np.percentile(angular,95))
    cp95 = float(np.percentile(cross,95))
    n_sphere = sum(row["visible_corners"]>=LIMITS["minimum_visible_corners"] for row in rows)
    passed = (not rejected and len(rows)>=LIMITS["minimum_pairs"] and
              med<=LIMITS["median_epipolar_deg"] and p95<=LIMITS["p95_epipolar_deg"] and
              cp95<=LIMITS["p95_crossview_rms_px"] and n_sphere>=LIMITS["minimum_sphere_pairs"])
    return dict(profile=PROFILE,validation_pairs=len(rows),rejected=rejected,
                evaluated_corners=len(angular),sphere_common_corners=len(sphere_angles),
                sphere_usable_pairs=n_sphere,median_epipolar_deg=med,p95_epipolar_deg=p95,
                sphere_p95_epipolar_deg=float(np.percentile(sphere_angles,95)) if sphere_angles else None,
                p95_crossview_rms_px=cp95,criteria=LIMITS,numeric_checks_passed=bool(passed),
                per_pair=rows)


def solve(source, dest, max_nfev):
    cal,m = f.parameters(source)
    cfg = cal["config"]
    if cfg["output"]["equirectangular_fov_deg"] != [160.0,120.0]:
        raise ValueError("This profile requires the 160 x 120 degree source layout")
    pairs,rejected = f.load_pairs(source,"train",cfg)
    ids = set(cal["training_ids"])
    if len(pairs) != 80 or len(ids) != 80 or {p[0]["id"] for p in pairs} != ids or rejected:
        raise ValueError("Expected the same 80 usable training IDs as the baseline")
    obj = f.object_points(cfg)
    x, before, after = fit_stereo(obj,pairs,m,max_nfev)
    k1,d1,k2,d2,r,t = unpack(x)
    m.update(K1=k1,D1=d1,K2=k2,D2=d2,R=r,T=t.reshape(3,1))
    baseline = float(np.linalg.norm(t))
    if not np.isfinite(baseline) or baseline < 1e-6:
        raise ValueError("Invalid baseline")
    rectification(m,cfg)
    cal.update({k:v.tolist() for k,v in m.items()})
    per_view = []
    for i,(rec,l,rr) in enumerate(pairs):
        p=x[22+6*i:28+6*i]
        per_view.append(dict(id=rec["id"],left=f.rms_points(project(obj,p,k1,d1),l),
                             right=f.rms_points(project(obj,transform_pose(p,r,t),k2,d2),rr)))
    le=np.array([p["left"] for p in per_view])
    re=np.array([p["right"] for p in per_view])
    cal.update(profile=PROFILE,created_utc=datetime.now(timezone.utc).isoformat(),
               baseline_m=baseline,opencv_version=cv2.__version__,
               rms_px=dict(left=float(np.sqrt(np.mean(le**2))),right=float(np.sqrt(np.mean(re**2))),stereo=after),
               per_view_rms_px=per_view,monotonic_half_fov_deg=dict(left=90.,right=90.),
               refinement=dict(initial_joint_rms_px=before,final_joint_rms_px=after,
                               source_calibration_sha256=digest(source/"calibration.json"),
                               training_manifest_sha256=digest(source/"train/pairs.jsonl"),
                               source_session=source.name),
               status="requires immersive numeric validation and physical/runtime checks")
    for name,pos,k,d in (("left",1,k1,d1),("right",2,k2,d2)):
        p=np.concatenate([pair[pos] for pair in pairs]).reshape(-1,2)
        unit=rays(p,k,d)
        sw,sh=cfg["camera"]["sbs_size"][0]//2,cfg["camera"]["sbs_size"][1]
        cal["corner_coverage"][name]=dict(min_xy_px=p.min(axis=0).tolist(),max_xy_px=p.max(axis=0).tolist(),
             convex_hull_fraction=float(cv2.contourArea(cv2.convexHull(p.astype(np.float32)))/(sw*sh)),
             max_observed_angle_deg=float(np.rad2deg(np.arccos(np.clip(unit[:,2],-1,1))).max()))
    dest.mkdir(parents=True,exist_ok=False)
    f.write_json(dest/"calibration.json",cal)
    f.write_json(dest/"session.json",f.read_json(source/"session.json"))
    print(json.dumps(dict(rms_px=cal["rms_px"],baseline_m=baseline,candidate=str(dest)),indent=2))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root",type=Path,required=True)
    parser.add_argument("--source-session",required=True)
    parser.add_argument("--candidate-session",required=True)
    parser.add_argument("command",choices=("solve","validate","diagnose-train","export"))
    parser.add_argument("--max-nfev",type=int,default=250)
    args=parser.parse_args()
    cv2.setNumThreads(2)
    root=args.project_root.resolve()/".runtime/head-calibration"
    for n in (args.source_session,args.candidate_session):
        if not n or Path(n).name!=n or n in (".",".."):
            raise ValueError("Session must be a single folder name")
    source,dest=root/args.source_session,root/args.candidate_session
    if source.resolve()==dest.resolve():
        raise ValueError("Candidate must be separate from original session")
    if args.command=="solve":
        solve(source,dest,args.max_nfev)
        return 0
    cal,m=f.parameters(dest)
    if cal.get("profile")!=PROFILE or cal["refinement"]["source_session"]!=source.name:
        raise ValueError("Wrong candidate profile/source")
    if digest(source/"train/pairs.jsonl")!=cal["refinement"]["training_manifest_sha256"]:
        raise ValueError("Source training manifest changed")
    if args.command=="export":
        report=f.read_json(dest/"validation-report.json")
        if (report.get("profile")!=PROFILE or
            report.get("validation_manifest_sha256")!=digest(source/"validation/pairs.jsonl")):
            raise ValueError("Validation data changed or wrong profile")
        args.session=dest.name
        args.project_root=args.project_root.resolve()
        args.view="equirectangular"
        f.export_maps(args,cal["config"])
        return 0
    split="train" if args.command=="diagnose-train" else "validation"
    # Fail closed: remove an old PASS before recalculating a formal report.
    target=dest/("training-diagnosis.json" if split=="train" else "validation-report.json")
    if split=="validation":
        f.write_json(target,dict(profile=PROFILE,numeric_checks_passed=False,status="evaluation in progress"))
    report=evaluate(source,split,cal,m)
    report.update(calibration_sha256=digest(dest/"calibration.json"),
                  validation_manifest_sha256=digest(source/split/"pairs.jsonl"),
                  manual_checks_required=["physical eye order and baseline",
                      "fresh independent holdout after algorithm development",
                      "actual video producer mapping and calibration ID",
                      "head hand-eye, synchronized joints and binocular arm overlay"])
    if split=="train":
        report["numeric_checks_passed"]=False
        report["status"]="training diagnostic only"
    f.write_json(target,report)
    print(json.dumps({k:v for k,v in report.items() if k!="per_pair"},indent=2))
    return 0 if split=="train" or report["numeric_checks_passed"] else 2


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except (ValueError,OSError,cv2.error) as exc:
        print("ERROR:",exc)
        raise SystemExit(1)
