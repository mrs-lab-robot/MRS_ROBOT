"""Offline synthetic checks; no ROS graph or hardware required."""
import sys
from pathlib import Path
import unittest
import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from head_handeye_calibration import (JOINTS, rigid, inverse, fk, load_chain,
    matched_joints, diversity, solve_handeye, eye_matrices, stereo_board, evaluate, rotation_deg)

ROOT = Path(__file__).resolve().parents[6]

def pose(rv, t):
    return rigid(cv2.Rodrigues(np.array(rv, dtype=float))[0], t)

class CalibrationTests(unittest.TestCase):
    def test_static_feedback(self):
        stamp = 1_000_000_000
        history = {j: [(stamp+i*50_000_000, .1, 10+i*.05) for i in range(-5, 6)] for j in JOINTS}
        q, _ = matched_joints(history, stamp+10_000_000, 10.01)
        self.assertAlmostEqual(q[JOINTS[0]], .1)
        history[JOINTS[0]][0] = (stamp-250_000_000, .2, 9.75)
        with self.assertRaises(ValueError):
            matched_joints(history, stamp, 10.)
        with self.assertRaises(ValueError):
            matched_joints({j: [] for j in JOINTS}, stamp, 10.)

    def test_single_axis_rejected(self):
        with self.assertRaises(ValueError):
            diversity([pose([0,0,a],[0,0,0]) for a in np.linspace(-.6,.6,20)])

    def test_synthetic_two_axis_eye_in_hand(self):
        # Match the actual head pitch->yaw geometry; X is a fixed optical mount.
        urdf = ROOT / "openflex_ws/src/openflex_integrated/openarmx_integrated_description/urdf/openarmx_integrated_robot.urdf.xacro"
        chain = load_chain(urdf)
        x = pose([0.05,-0.08,0.03], [.02,.01,.06])
        board = pose([.1,.04,0], [.02,.03,.8])
        K = np.array([[700.,0,960],[0,700,540],[0,0,1]])
        m = {"K1":K,"K2":K,"D1":np.zeros((4,1)),"D2":np.zeros((4,1)),
             "R":np.eye(3),"T":np.array([[-.06],[0],[0]]),"R1":np.eye(3),"R2":np.eye(3)}
        obj = np.zeros((1,72,3)); obj[0,:,:2] = np.mgrid[:9,:8].T.reshape(-1,2)*.02
        rows = []
        for i, (p,y) in enumerate((p,y) for p in np.linspace(-.3,.3,5) for y in np.linspace(-.4,.4,5)):
            g = fk(chain,{JOINTS[0]:p,JOINTS[1]:y})
            c = inverse(g @ x) @ board
            right = rigid(m["R"],m["T"]) @ c
            corners = [cv2.fisheye.projectPoints(obj,cv2.Rodrigues(t[:3,:3])[0],t[:3,3].reshape(3,1).copy(),K,m["D1"])[0] for t in (c,right)]
            estimated, _ = stereo_board(obj,*corners,m)
            rows.append((str(i),g,estimated,corners,[0,0]))
        estimate, fixed, report = solve_handeye(rows,obj,m)
        np.testing.assert_allclose(estimate,x,atol=1e-5)
        np.testing.assert_allclose(fixed,board,atol=1e-5)
        stats,_ = evaluate(rows,estimate,fixed,obj,m)
        self.assertLess(stats["p95_reprojection_px"],1e-3)
        eyes = eye_matrices(estimate,m)
        self.assertAlmostEqual(np.linalg.norm(eyes["left"][:3,3]-eyes["right"][:3,3]),.06,places=6)
        np.testing.assert_allclose(eyes["left"],x @ np.diag([1,-1,-1,1]),atol=1e-5)

if __name__ == "__main__":
    unittest.main()
