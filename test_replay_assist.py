import unittest
from types import SimpleNamespace
import cv2
import numpy as np

from clip_review import Analysis, SIZE, pace
from clip_studio import Studio
from replay_assist import inspect_puck, puck_suggestion, transfer


class GapTests(unittest.TestCase):
    def setUp(self):
        self.rows={i:{"size":[1920,1080],"image_to_ice":np.diag([.03,.02,1]).tolist(),
                      "puck_px":[600+2*i,420]} for i in range(6)}
        self.rows[2]["puck_px"]=None

    def test_gap(self):
        result=puck_suggestion(self.rows,2,30,SIZE)
        self.assertEqual(result["point"],[604,420])
        self.assertIsNone(self.rows[2]["puck_px"])
        self.assertIsNone(puck_suggestion(self.rows,1,30,SIZE))
        self.rows[3]["puck_px"]=None
        self.assertEqual(puck_suggestion(self.rows,3,30,SIZE)["gap_frames"],2)
        self.assertIsNone(puck_suggestion(self.rows,3,15,SIZE))
        self.rows[4]["puck_px"]=None
        self.assertIsNone(puck_suggestion(self.rows,3,30,SIZE))

    def test_disagreement_and_missing_calibration(self):
        self.rows[4]["puck_px"]=[900,420]
        self.assertIsNone(puck_suggestion(self.rows,2,30,SIZE))
        self.rows[4]["puck_px"]=[608,420]
        self.rows[2]["image_to_ice"]=None
        self.assertIsNone(puck_suggestion(self.rows,2,30,SIZE))

    def test_dark_gate(self):
        frame=np.full((1080,1920,3),210,np.uint8)
        draft=puck_suggestion(self.rows,2,30,SIZE)
        self.assertIsNone(inspect_puck(frame,draft))
        cv2.ellipse(frame,(606,420),(5,3),0,0,360,(30,30,30),-1)
        value=inspect_puck(frame,draft)
        self.assertEqual(value["point"],[604,420])
        cv2.line(frame,(606,420),(585,390),(20,20,20),3)
        self.assertIsNone(inspect_puck(frame,draft))


class FlowTests(unittest.TestCase):
    def test_translation(self):
        rng=np.random.default_rng(3)
        a=rng.integers(0,255,(400,700,3),dtype=np.uint8)
        b=cv2.warpAffine(a,np.float32([[1,0,8],[0,1,-4]]),(700,400))
        row=dict(tracks=[{"box":[240,100,300,180]}])
        result=transfer(a,b,row,row,np.eye(3),[[120,200],[170,230]])
        np.testing.assert_allclose(result["posts"],[[128,196],[178,226]],atol=.5)
        self.assertLess(result["holdout_median_px"],1)

    def test_no_features(self):
        empty=np.zeros((400,700,3),np.uint8)
        with self.assertRaises(ValueError):
            transfer(empty,empty,dict(tracks=[]),dict(tracks=[]),np.eye(3),None)

    def test_unsupported_transfer(self):
        a=Analysis.__new__(Analysis)
        a.run_id="one"
        for delta,confirmed in [(0,True),(6,True),(1,False)]:
            with self.assertRaises(ValueError):
                a.propagate(dict(run_id="one",frame=10,to=10+delta,confirmed=confirmed))


class TimeAndStudioTests(unittest.TestCase):
    def test_interval(self):
        positions={i:[.2*i,1] for i in range(8)}
        t=pace(1,7,30,2,positions,True,4)
        self.assertEqual(t["seconds_range"],[.1,.2])
        self.assertEqual(t["minimum_average_mps_range"],[10,20])
        self.assertNotIn("reachable",t)
        with self.assertRaises(ValueError):
            pace(1,7,30,2,positions,True,8)
        positions.pop(5)
        self.assertEqual(pace(1,7,30,2,positions,True,4)["status"],"unknown")

    def test_bounded_window(self):
        a=Analysis.__new__(Analysis)
        a.start,a.end,a.fps=11,14,30
        a.frames={i:dict(frame_sha256=str(i),puck_px=None,tracks=[dict(id=9,box=[0,0,1,1])]) for i in range(11,15)}
        self.assertEqual([p["frame"] for p in a.release_preview(11,9,14)["frames"]],[12,13,14])
        with self.assertRaises(ValueError):
            a.release_preview(11,9,15)

    def test_studio_requires_identity(self):
        a=SimpleNamespace(frames={},evaluate=lambda request:({"plans":[{}]},None))
        studio=Studio(a,1)
        base=dict(frame=592,track_id=32,foot=[12,15],matrix=np.eye(3).tolist())
        studio.profiles[592]=base
        for edit in [dict(frame=150),dict(track_id=6),dict(foot=[13,15]),dict(matrix=None),dict(protected=[[]])]:
            with self.assertRaises(ValueError):
                studio.resolve(dict(request=dict(base,**edit),index=0))


if __name__=="__main__":
    unittest.main()
