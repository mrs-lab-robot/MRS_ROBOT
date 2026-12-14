#!/usr/bin/env python3
"""Synthetic, offline regression tests; run on the robot before using real data."""
import unittest
import cv2
import numpy as np
import head_immersive_calibration as c
import head_fisheye_calibration as f


class ImmersiveTests(unittest.TestCase):
    def setUp(self):
        self.k = np.array([[489.,0.,930.],[0.,488.,555.],[0.,0.,1.]])
        self.d = np.array([.0815,-.0177,.0037,-.00036]).reshape(4,1)
        self.obj = f.object_points({"board":{"inner_corners":[9,8],"square_size_m":.02}})

    def test_forward_ray_inversion_at_edge(self):
        a = np.deg2rad(np.array([0.,35.,60.,80.,85.]))
        v = np.column_stack([np.sin(a), np.zeros_like(a), np.cos(a)])
        p = cv2.fisheye.projectPoints(v.reshape(1,-1,3), np.zeros(3),np.zeros(3),self.k,self.d)[0]
        np.testing.assert_allclose(c.rays(p,self.k,self.d), v, atol=1e-10)

    def test_nonmonotonic_rejected(self):
        self.assertFalse(c.monotonic(np.array([-1.,0.,0.,0.])))
        with self.assertRaises(ValueError):
            c.rays(np.array([[900.,500.]]),self.k,np.array([-1.,0.,0.,0.]))

    def test_pose_and_bidirectional_projection(self):
        x = np.array([.2,-.4,.08,.85,-.08,.25])
        p = c.project(self.obj,x,self.k,self.d)
        err,fit = c.estimate_pose(self.obj,p,self.k,self.d)
        self.assertLess(err,1e-5)
        np.testing.assert_allclose(c.project(self.obj,fit,self.k,self.d),p,atol=1e-5)
        r=cv2.Rodrigues(np.array([.006,.014,-.009]))[0]
        t=np.array([-.082,.001,-.002])
        right=c.project(self.obj,c.transform_pose(x,r,t),self.k,self.d)
        e=c.epipolar(c.rays(p,self.k,self.d),c.rays(right,self.k,self.d),r,t)
        self.assertLess(np.max(e),1e-6)
        right[:,1]+=2
        self.assertGreater(np.median(c.epipolar(c.rays(p,self.k,self.d),c.rays(right,self.k,self.d),r,t)),.01)

    def test_sphere_coverage(self):
        a=np.deg2rad([0.,70.,85.])
        v=np.column_stack([np.sin(a),np.zeros(3),np.cos(a)])
        uv,valid=c.sphere_coordinates(v,np.eye(3),[160.,120.],[1920,1080])
        np.testing.assert_allclose(uv[0],[959.5,539.5])
        np.testing.assert_array_equal(valid,[True,True,False])

    def test_camera_pack(self):
        k,d=c.unpack_camera(c.pack_camera(self.k,self.d))
        np.testing.assert_allclose(k,self.k)
        np.testing.assert_allclose(d,self.d)


if __name__=="__main__":
    unittest.main()
