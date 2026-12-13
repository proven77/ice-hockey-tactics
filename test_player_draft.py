"""No weights, archived jobs or ComfyUI required."""
from concurrent.futures import Future
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from draft_render import DraftService, edit_mask, job_key, load_cached, prepare_scene, repair_ice
from defense_review import Review, repair_workflow
from player_draft import Extractor, match, contact_candidates
from prepare_player_redraw import json_file
from what_if import composite, placement_report


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.image=np.full((360,640,3),220,np.uint8)
        self.image[110:201,120:151]=60
        row=dict(tracks=[dict(id=9,box=[120,110,150,200]),dict(id=8,box=[430,160,460,220])],
                 size=[640,360],frame_sha256="frame",puck_px=[310,200])
        self.a=SimpleNamespace(run_id="run",frames={1:row},image=lambda i:self.image,video=Path("clip.mp4"))
        self.req=dict(run_id="run",frame=1,track_id=9,foot=[135,200],
                      matrix=[[.05,0,0],[0,.05,0],[0,0,1]],puck=None)
        self.plan=dict(target_m=[11,10],target_px=[220,200],distance_m=4.25)
        self.draft=dict(binding="v1",box=row["tracks"][0]["box"],crop=[50,60,200,200],contacts=[],
                        body=[[[120,110],[150,110],[150,200],[120,200]]],flags=[],joints={})
        points=dict(neck=[135,124],l_shoulder=[142,125],r_shoulder=[127,125],r_wrist=[145,155],
                    r_hip=[130,155],l_hip=[140,155],l_knee=[140,172],r_knee=[131,171],
                    r_ankle=[135,192],l_ankle=[145,188])
        self.edits=dict(binding="v1",checked=True,ankle="r_ankle",joints=points,
                        stick=[[145,155],[180,191],[191,187]],strokes=[])

    def scene(self):
        return prepare_scene(self.a,self.req,self.draft,self.edits,self.plan)

    def test_match_ignores_candidate_order_and_rejects_tie(self):
        box=[10,10,50,50]
        self.assertEqual(match(box,[[60,10,90,50],box],"mask"),(1,1.))
        for boxes in ([],[[80,70,120,95]],[box,[11,10,51,50]]):
            with self.assertRaises(ValueError):
                match(box,boxes,"mask")

    def test_contact_requires_nearby_silhouette(self):
        mask=np.zeros((100,100),np.uint8)
        mask[65:76,45:56]=255
        mask[92:,43:58]=255
        self.assertEqual(contact_candidates(mask,dict(r_ankle=[50,65],l_ankle=[20,60]),[5,0,90,90]),
                         [dict(ankle="r_ankle",point=[50,75])])

    def test_invalid_input_rejected_before_loading_models(self):
        model=Extractor()
        model._load=Mock(side_effect=AssertionError)
        for values in (dict(run_id="stale"),dict(track_id=123),dict(frame=True),dict(track_id=8)):
            with self.assertRaises(ValueError):
                model.extract(self.a,{**self.req,**values})

    def test_cache_does_not_share_user_edits(self):
        model=Extractor()
        model._load=Mock()
        model._infer=Mock(return_value={"joints":{"neck":[100,150]}})
        item=model.extract(self.a,self.req)
        item["joints"]["neck"][0]=0
        self.assertEqual(model.extract(self.a,self.req)["joints"]["neck"][0],100)
        model._infer.assert_called_once()

    def test_preview_protects_everything_outside_the_edit(self):
        scene,fixture,placement=self.scene()
        self.assertEqual(fixture["repair_run"],"opencv_ice_gradient")
        result=composite(scene.background[0],scene.player,placement)
        _,report=placement_report(self.image,result,scene.player,placement)
        self.assertEqual(report["protected_changed_pixels"],0)
        self.assertEqual(report["outside_mask_changed_pixels"],0)
        self.assertLess(report["anchor_roundtrip_error_m"],1e-8)
        self.assertEqual(result[140,130,0],220)
        self.assertEqual(result[140,215,0],60)

    def test_mixed_background_and_hole(self):
        img=np.random.default_rng(22).integers(0,256,self.image.shape,dtype=np.uint8)
        mask=np.zeros(img.shape[:2],np.uint8)
        mask[110:150,100:160]=255
        mask[120:130,114:123]=0
        fixed,method=repair_ice(img,mask,np.zeros_like(mask,bool))
        self.assertEqual(method,"opencv_telea_local")
        np.testing.assert_array_equal(img[mask==0],fixed[mask==0])

    def test_erase_survives_player_preparation(self):
        self.edits["strokes"]=[dict(add=False,width=6,points=[[133,155]])]
        scene,_,_=self.scene()
        x,y=scene.player.origin_px
        self.assertEqual(scene.player.body_alpha[155-y,133-x],0)
        self.edits["strokes"][0]["points"]=[[265,155]]
        with self.assertRaises(ValueError):
            edit_mask(self.draft,self.edits,self.image.shape[:2])

    def test_stale_unchecked_incomplete_and_flagged(self):
        for edit in (dict(binding="v2"),dict(checked=False),dict(ankle="neck"),dict(stick=[]),
                     dict(stick=[[60,60],[80,80],[85,80]]),dict(joints={})):
            with self.assertRaises(ValueError):
                prepare_scene(self.a,self.req,self.draft,{**self.edits,**edit},self.plan)
        self.draft["flags"]=["overlap"]
        with self.assertRaises(ValueError):
            self.scene()

    def test_source_and_destination_protection(self):
        for puck in ([130,120],[220,200]):
            self.req["puck"]=puck
            with self.assertRaises(ValueError):
                self.scene()
        self.req["puck"]=None
        self.req["protected"]=[[[123,120],[141,123],[132,148]]]
        with self.assertRaises(ValueError):
            self.scene()

    def test_key_survives_browser_number_format_but_not_target_change(self):
        self.assertEqual(job_key({"matrix":[1.0,2.0]}),job_key({"matrix":[1,2]}))
        self.assertNotEqual(job_key({"index":0}),job_key({"index":1}))

    def test_fixed_case_still_checks_mask_after_ultralytics_import(self):
        with TemporaryDirectory() as temp:
            path=Path(temp)
            case=dict(video="test.mp4",frame=5,track_id=9)
            graph=repair_workflow("image","mask","result",103)
            json_file(path/"comfy-workflow-api.json",graph)
            json_file(path/"report.json",dict(source_video="test.mp4",source_frame=5,track_id=9,
                                               seed=103,comfy_prompt_id="test"))
            repair=np.zeros(self.image.shape[:2],np.uint8)
            cv2.imwrite(str(path/"repair-mask.png"),repair)
            for filename in ("original.png","repaired-background.png"):
                cv2.imwrite(str(path/filename),self.image)
            review=SimpleNamespace(case=case,frame=self.image,player=SimpleNamespace(repair=repair))
            with patch.object(cv2,"imread",side_effect=AssertionError):
                self.assertEqual(Review.cached_background(review,path)[1],"test")
                repair[0,0]=255
                with self.assertRaises(ValueError):
                    Review.cached_background(review,path)

    def test_contact_bound_to_actual_image_and_source(self):
        with TemporaryDirectory() as root:
            srv=DraftService(self.a,"cpu",8191,Path(root))
            payload=dict(request=self.req,index=0,edits=self.edits)
            key=job_key(payload)
            folder=Path(root)/key/"a"
            folder.mkdir(parents=True)
            json_file(folder/"source.json",dict(payload=payload))
            image=folder/"redrawn.png"
            cv2.imwrite(str(image),self.image)
            job=Future()
            job.set_result(dict(frame=1,attempt="a",sha256=sha256(image.read_bytes()).hexdigest()))
            srv.jobs[key]=job
            self.a.evaluate=Mock(return_value=(dict(plans=[self.plan],image_to_ice=self.req["matrix"]),None))
            result=srv.contact(key,[223,200])
            self.assertAlmostEqual(result["measurement"]["error_m"],.15)
            self.assertEqual(result["measurement"]["error_px"],3)
            json_file(folder/"source.json",dict(payload={**payload,"index":1}))
            with self.assertRaises(ValueError):
                srv.contact(key,[220,200])
            image.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                srv.image(key)

    def test_stale_cached_target_refused_before_showing_file(self):
        with TemporaryDirectory() as root:
            directory=Path(root)
            scene,fixture,placement=self.scene()
            draft=dict(self.draft,frame=1,track_id=9)
            json_file(directory/"result.json",dict(id="job",frame=1,track_id=9,binding="v1",
                                                   target_m=[12,10],attempt="0"*32))
            with self.assertRaisesRegex(ValueError,"目標"):
                load_cached(directory,"job",scene,fixture,placement,draft)


if __name__=="__main__":
    unittest.main()
