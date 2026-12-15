"""Offline profile checks; run with VR venv: python -m unittest server.test_handeye_profiles."""
import unittest
from .handeye_profiles import load_preview_profile

class ProfileTests(unittest.TestCase):
    def test_all_profiles(self):
        p=[load_preview_profile(x) for x in "ABCDE"]
        self.assertEqual(len({x["registration"]["previewVariant"] for x in p}),5)
        self.assertEqual([len(x["training_ids"]) for x in p],[30,30,30,30,22])
        self.assertEqual(p[-1]["training_ids"][0],"0009")
        self.assertEqual(p[-1]["training_ids"][-1],"0030")
        self.assertEqual(p[0]["registration"]["axisDisplacementMm"],0)
        self.assertTrue(all(x["registration"]["experimentalPreview"] for x in p))
    def test_unknown(self):
        for x in ("", "F", "../A"):
            with self.assertRaises(ValueError):
                load_preview_profile(x)
