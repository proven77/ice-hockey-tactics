import json
from pathlib import Path
from types import SimpleNamespace
import unittest

import numpy as np

from clip_review import Analysis, pace
from defense_review import blade_case, compare_contact
from fit_clip_rink import refine
from shot_lane import ShotLane
from what_if import ROOT, project


class ContactTests(unittest.TestCase):
    def test_goalmouth(self):
        case = json.loads((ROOT / "what_if_shot_case.json").read_text(encoding="utf-8"))
        H = np.array(case["image_to_ice"])
        shot = case["shot_lane"]
        lane = ShotLane(project(H, shot["puck_px"]), [project(H,p) for p in shot["goal_posts_px"]], .45)
        player = SimpleNamespace(image_to_ice=H, repair=np.zeros((1080,1920),np.uint8))
        for expected, point, planned, marked in [
            ([1002.5201,523.8177],[1001.6451,528.3541],86.15,75.62),
            ([1085.8546,526.3162],[1086.6463,529.5194],40.72,30.75)]:
            target = project(H,expected).tolist()
            report = {"expected_contact_px": expected, "target_m":target,
                      "human_review":{"decision":"reject","contact_measurement":{"frame_px":point}}}
            value = compare_contact(report, player, lane)
            self.assertEqual(value["status"], "near_threshold")
            self.assertAlmostEqual(value["planned_pct"], planned, places=2)
            self.assertAlmostEqual(value["marked_pct"], marked, places=2)
            self.assertTrue(value["prefer_preview"])
            self.assertFalse(value["central_changed"])
            self.assertEqual(report["target_m"], target)
            self.assertNotIn("marked_pct", compare_contact(report, player, None))

    def test_central_flip(self):
        player = SimpleNamespace(image_to_ice=np.diag([.01,.01,1]), repair=np.zeros((900,1200)))
        lane = ShotLane([1,4], [[10,3],[10,5]],.45)
        report = {"target_m":[5,4.44],"expected_contact_px":[500,444],
                  "position_review":{"contact_measurement":{"frame_px":[500,447]}}}
        result = compare_contact(report,player,lane)
        self.assertTrue(result["central_changed"])
        self.assertTrue(result["prefer_preview"])
        self.assertEqual(result["status"], "estimated_within_threshold")
        self.assertEqual(compare_contact({},player,lane)["status"],"unmarked")

    def test_versioned_anchor(self):
        old = json.loads((ROOT/"what_if_shot_case.json").read_text(encoding="utf-8"))
        new = blade_case(old)
        self.assertNotEqual(old["source_foot_px"],new["source_foot_px"])
        self.assertEqual(old["source_foot_px"],[1047,454])
        with self.assertRaises(ValueError):
            blade_case(dict(old, track_id=8))


class CalibrationTests(unittest.TestCase):
    def test_holdout_is_not_fitted(self):
        for file in ("clip_example.json", "clip_example_827.json"):
            data = json.loads((ROOT / file).read_text(encoding="utf-8"))
            notes = data["calibration_notes"]
            def calculate():
                return refine(data["matrix"], notes, data["side"], (1920,1080))
            reference = calculate()
            self.assertLess(reference["max_abs_radial_error_m"], .06)
            notes["holdout"][0][1] += 30
            changed = calculate()
            self.assertEqual(changed["matrix"], reference["matrix"])
            self.assertNotEqual(changed["holdout_radial_errors_m"], reference["holdout_radial_errors_m"])
            notes["holdout"][0] = notes["circles"][0][0]
            with self.assertRaises(ValueError):
                calculate()


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.a = Analysis.__new__(Analysis)
        self.a.fps=30
        self.a.run_id="test"
        self.a.video=Path("local.mp4")
        self.a.image=lambda index: None
        self.a.end=12
        self.a.positions={4:{10:[50,12],11:[50.2,12],12:[50.4,12]}}
        self.a.frames={10:{"frame_sha256":"digest","size":[2000,1000],"puck_px":[1400,390],
                           "image_to_ice":np.diag([1/30,1/30,1]).tolist(),
                           "tracks":[{"id":4,"team":1,"foot":[1500,360]}]}}
        self.body=dict(run_id="test",frame=10,track_id=4,confirmed=True,targets=[[52,13],[52,15]],
                       shot_confirmed=True,puck=[1400,390],posts=[[1728,361],[1728,416]],side="right")

    def evaluate(self,**kwargs):
        return self.a.evaluate(dict(self.body,**kwargs))[0]

    def test_distinct_plans_and_export(self):
        result=self.evaluate()
        left,right=result["plans"]
        self.assertEqual(result["mode"],"geometry_only")
        self.assertTrue(left["defense"]["after"]["central_blocked"])
        self.assertFalse(right["defense"]["after"]["central_blocked"])
        self.assertNotEqual(left["animation"]["end_marker_px"],right["animation"]["end_marker_px"])
        self.assertEqual(self.a.evaluate(json.loads(json.dumps(result["request"])))[0],result)

    def test_missing_or_wrong_evidence(self):
        for change in (dict(puck=None),dict(posts=None),dict(side="left"),dict(shot_confirmed=False),
                       dict(posts=[[1728,361],[1728,441]])):
            d=self.evaluate(**change)["plans"][0]["defense"]
            self.assertEqual(d["status"],"needs_review")
            self.assertNotIn("after",d)

    def test_invalid_requests(self):
        for change in (dict(run_id="old"),dict(frame=99),dict(track_id=99),dict(confirmed=False),
                       dict(matrix=None),dict(matrix=[[0]*3]*3),dict(targets=[[0,0]]),
                       dict(targets=[[float("nan"),5]]),dict(release=20),
                       dict(protected=[[[1550,380],[1570,380],[1570,400],[1550,400]]])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.evaluate(**change)

    def test_pace(self):
        plan=self.evaluate(time_confirmed=True,release=12)["plans"][0]
        t=plan["timing"]
        self.assertAlmostEqual(t["seconds"],2/30)
        self.assertAlmostEqual(t["minimum_average_mps"],plan["distance_m"]*15)
        self.assertAlmostEqual(t["observed_average_mps"],6)
        self.assertNotIn("reachable", t)

    def test_unverified_time_missing_id_jump(self):
        for end,positions,ok in [(None,{},False),(2,{},True),(2,{0:[1,1],1:[1,2],2:[1,3]},True),
                                 (1,{0:[1,1],1:[1,1]},False)]:
            t=pace(0,end,30,4,positions,ok)
            self.assertEqual(t["status"],"unknown")
            self.assertNotIn("minimum_average_mps",t)
        with self.assertRaises(ValueError):
            pace(10,10,30,4,{},True)


if __name__ == "__main__":
    unittest.main()
