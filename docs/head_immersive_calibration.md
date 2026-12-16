# Immersive-only stereo calibration (experimental, offline)

Base: 356037e. Scope: raw fisheye stereo calibration and equirectangular
160 x 120 degree numeric validation. No changes to the online video forwarder,
WebXR renderer, planar mode, URDF, robot motion, or existing capture wizard.

The base branch source configuration and robot forwarder use 160 x 120 degree
longitude/latitude textures. The forwarder still uses approximate lens settings;
the offline calibrated maps are NOT loaded into the live producer by this change.
No claim of actual virtual/real arm alignment is made.

## Existing data

Use the original openflex-20mm-03 session with the successful 80-pair calibration
(0045 excluded, replacement included) and the 20 diagnostic validation pairs.
No raw files or original calibration/report are modified. The new candidate
directory stores results only; do not capture into it using the old stereo wizard.

On Ubuntu 22.04 with the system Python, OpenCV, NumPy, PyYAML and SciPy:

```bash
cd ~/openflex_all
export PYTHONNOUSERSITE=1
CAL="$PWD/openflex_ws/src/openflex_head/openarmx_head_visio_h264/scripts/calibration"
SRC=openflex-20mm-03
DST=openflex-20mm-03-immersive-v1
/usr/bin/python3 -B -u "$CAL/head_immersive_calibration.py" --project-root "$PWD" --source-session "$SRC" --candidate-session "$DST" solve
/usr/bin/python3 -B -u "$CAL/head_immersive_calibration.py" --project-root "$PWD" --source-session "$SRC" --candidate-session "$DST" diagnose-train
/usr/bin/python3 -B -u "$CAL/head_immersive_calibration.py" --project-root "$PWD" --source-session "$SRC" --candidate-session "$DST" validate
```

Use the commands above for immersive stereo optimization. For hand-eye capture
after stereo validation, use `scripts/head-handeye-calibration.sh` or the offline
`scripts/head-handeye-immersive-wizard-54e373d.sh`. The hand-eye wizard checks the
calibration files rather than requiring a fixed Git commit.
If joint optimization does not converge, no candidate is created; inspect the
error and optionally retry with --max-nfev 800. If the candidate exists, choose
a different candidate name for another solve. If validation exits 2, preserve
the report and do not export or start hand-eye capture. Do not tune against the
20 validation poses to obtain an apparent pass.

## Algorithm

The existing 80 training IDs and baseline model are mandatory. A monotonic
fisheye polynomial is inverted by bisection (rather than clipping the distorted
angle to pi/2). IPPE and iterative PnP candidates are refined in the original
fisheye pixel domain. Sparse nonlinear least squares optimizes both cameras'
intrinsics, distortion, relative SE(3), and all board poses using training images
only. A fixed-camera joint-board-pose fit is the baseline. Reject a nonconverged,
nonmonotonic or invalid-depth solution. Focal lengths and principal points have
broad bounds around the starting parameters. The old 80-pair calibration stays
available as a reference.

The new validation uses all detected corners for bidirectional raw cross-view
RMS and symmetric angular epipolar distance. Equirectangular coverage uses
actual rectifying rotations and 160 x 120 degrees; a pair outside the output
still contributes raw geometric errors. Coverage is reported per sample.
Provisional engineering thresholds: 20 usable pairs without detection rejects,
angular median <= 0.04 deg, P95 <= 0.08 deg, P95 of per-pair maximum of the two
cross-view RMS values <= 1 px, and at least 10 pairs with >=20 common spherical
corners. These angular budgets approximate the old near-center pixel budgets;
they are not a clinically validated VR comfort threshold. Coverage is a separate
sampling adequacy condition, not permission to ignore out-of-view errors.
A fresh independent holdout and real binocular overlay tests are required before
deployment; the existing 20 poses were used during algorithm development.

## Export and hand-eye

Only after successful numeric validation:

```bash
/usr/bin/python3 -B -u "$CAL/head_immersive_calibration.py" --project-root "$PWD" --source-session "$SRC" --candidate-session "$DST" export
```

This exports ONLY equirectangular maps under the candidate. The legacy
validated_parameters gate additionally checks source train/validation manifest
hashes for the immersive profile. It does not hash every image byte. The
hand-eye tool uses improved board-pose estimation for this profile and retains
its original numeric, motion, timestamp and disabled registration-draft checks.
When mechanically safe, use the candidate name as --stereo-session with the
existing head-handeye-calibration.sh CLI, and a NEW hand-eye session.
Do not move a damaged or unverified robot. A numeric stereo pass is not
authorization to enable registration: physical baseline and eye order,
live producer matching calibrated mapping and calibration ID, correct URDF,
joint/image time alignment, and per-eye overlay at multiple arm/head poses
must still be verified. No hardware state changes are made by these scripts.

To package stereo parameters, hand-eye candidates and relative map references
as YAML, see [VR calibration outputs](vr_calibration_outputs.md). This offline
export does not start a WebXR server or change the normal VR launch settings.
