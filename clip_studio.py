"""Optional local image comparison for explicitly matched, prepared D1 cases."""
import json
from threading import Lock

import numpy as np

from defense_review import Review, blade_case, png
from what_if import ROOT, composite, placement_report, PlacementError


# IDs belong to the full analysis, not the original short tracking run.
PROFILES = {
    592: ("4ab8eb6b57bb26c85b15cb5ce7cfc8c8d5087c0b19dbf2c0721a32590a9a9853",
          32, [996.5,310,1140,463], "what_if_shot_case.json","whatif-defense-step3-guided",
          [[53.400163503577105,12.501246390417988],[54.00120513712241,13.100882932041891]]),
    150: ("a6e4e2b2eed287b95b092398735b0184944c1274e398be1810d0195b96f2a95e",
          4, [899,375,971,550], "what_if_case.json","whatif-defense-step1",
          [[45.20091802464229,15.701567730686698],[44.10103164745628,16.300776219035736]])
}


class Studio:
    def __init__(self, analysis, comfy_port):
        self.analysis = analysis
        self.profiles = {}
        self.sessions = {}
        self.lock = Lock()
        self.port = comfy_port
        for i, (digest, track, box, filename, repair, targets) in PROFILES.items():
            row = analysis.frames.get(i)
            if not row or row["frame_sha256"] != digest or not any(
                    t["id"] == track and t["box"] == box for t in row["tracks"]):
                continue
            original = json.loads((ROOT / filename).read_text(encoding="utf-8"))
            case = blade_case(original)
            shot = case.get("shot_lane",{})
            self.profiles[i] = dict(frame=i,track_id=track,foot=case["source_foot_px"],
                                    matrix=case["image_to_ice"],puck=shot.get("puck_px"),
                                    posts=shot.get("goal_posts_px"),side=shot.get("goal_side",""),
                                    targets=targets,studio=True,source_track_id=case["track_id"])

    def session(self, frame):
        if frame not in self.profiles:
            raise ValueError("此來源沒有相符的姿態或遮罩")
        with self.lock:
            if frame not in self.sessions:
                _,_,_,filename,repair,_ = PROFILES[frame]
                case = blade_case(json.loads((ROOT / filename).read_text(encoding="utf-8")))
                review = Review(case, ROOT/"output-videos"/repair, self.port)
                if not np.array_equal(review.frame,self.analysis.image(frame)):
                    raise ValueError("來源影格不同")
                review.enable_redraw()
                self.sessions[frame] = review
            return self.sessions[frame]

    def resolve(self, payload):
        request, index = payload["request"], payload["index"]
        result, _ = self.analysis.evaluate(request)
        frame = request["frame"]
        profile = self.profiles.get(frame)
        if not profile or any(request.get(k)!=profile[k] for k in ("track_id","foot","matrix")):
            raise ValueError("D1、校正或冰刀已變更，請重新載入成圖範例")
        if request.get("protected"):
            raise ValueError("本次新增的保護區未納入生成遮罩，只能使用幾何模式")
        if type(index) is not int or not 0<=index<len(result["plans"]):
            raise ValueError("無效方案")
        review = self.session(frame)
        plan = result["plans"][index]
        try:
            placement, _ = review.describe_placement(plan["target_m"])
        except PlacementError as error:
            raise ValueError(error.user_message) from error
        if not np.allclose(placement.applied_foot_px,plan["target_px"],rtol=0,atol=1e-6):
            raise ValueError("指定站位與成圖投影不一致")
        return review, placement

    def preview(self, payload):
        review, placement = self.resolve(payload)
        edited = composite(review.background[0],review.player,placement)
        placement_report(review.frame,edited,review.player,placement)
        return png(edited)

    def job(self, payload):
        review, placement = self.resolve(payload)
        job = (review.redraw.get(payload["id"]) if "id" in payload
               else review.redraw.submit(placement.target_m.tolist()))
        if job["target_m"]!=placement.target_m.tolist():
            raise ValueError("成圖工作與目前方案不符")
        report = job.get("report",{})
        return {"id":job["id"],"state":job["state"],"target_m":job["target_m"],"error":job.get("error"),
                "frame":review.case["frame"], "source_track_id":review.case["track_id"],
                "track_id":payload["request"]["track_id"],"verification":report.get("verification"),
                "provenance":report.get("provenance"),"seed":report.get("seed"),
                "cache_key":report.get("cache_key")}

    def image(self,payload):
        if not payload.get("id") or self.job(payload)["state"]!="ready":
            raise ValueError("成圖尚未就緒")
        return self.session(payload["request"]["frame"]).redraw.image(payload["id"])
