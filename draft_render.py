"""Experimental rendering of a checked D1 draft, separate from the fixed-case cache."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from types import SimpleNamespace
from uuid import uuid4

import cv2
import numpy as np
import requests

from human_review import measure_contact
from player_draft import contours, digest, Extractor
from prepare_player_redraw import build_bundle, JOINT_NAMES, json_file
from redraw_player import pose_workflow, validate_pose_output, bundle_digest, generation_settings
from refine_player import upload, run_prompt, read_image, paste_refinement, contact_sheet
from what_if import (ROOT, prepare_player, place_player, mask_from_polygons, composite,
                     placement_report, check_comfy_ready, write_png, PlacementError)


PROMPT = ("Paused ice hockey broadcast, one skater in the same team colors and gear as the input. "
          "Match the pose guide and keep the same perspective and player size. One hockey stick, "
          "gloves and helmet, both skates intact, support blade touching the ice. Natural contact shadow "
          "and motion blur consistent with the original broadcast.")


def point(value, crop):
    x,y,w,h=crop
    xy=np.asarray(value,dtype=float)
    if xy.shape!=(2,) or not np.isfinite(xy).all() or (xy<[x,y]).any() or (xy>=[x+w,y+h]).any():
        raise ValueError("標點超出 D1 裁切範圍")
    return xy.tolist()


def edit_mask(draft, edits, shape):
    body=mask_from_polygons(shape,draft["body"])
    original=cv2.countNonZero(body)
    for stroke in edits.get("strokes",[]):
        points=np.array([point(p,draft["crop"]) for p in stroke["points"]])
        width=stroke["width"]
        if not len(points) or type(width) is not int or not 1<=width<=24 or type(stroke["add"]) is not bool:
            raise ValueError("筆刷尺寸或筆跡無效")
        color=255 if stroke["add"] is True else 0
        coords=np.rint(points).astype(np.int32)
        cv2.polylines(body,[coords],False,color,width)
        cv2.circle(body,tuple(coords[0]),width//2,color,-1)
    if not .45*original<=cv2.countNonZero(body)<=1.65*original:
        raise ValueError("遮罩變動過大，請重新擷取人物")
    return body


def protected_mask(row,request,shape):
    mask=mask_from_polygons(shape,request.get("protected",[]))
    for actor in row["tracks"]:
        if actor["id"]!=request["track_id"]:
            l,t,r,b=np.rint(actor["box"]).astype(int)
            cv2.rectangle(mask,(l-3,t-3),(r+3,b+3),255,-1)
    for xy in (row["puck_px"],request.get("puck")):
        if xy is not None:
            cv2.circle(mask,tuple(np.rint(xy).astype(int)),9,255,-1)
    if request.get("posts"):
        a,b=np.rint(request["posts"]).astype(int)
        height=round(np.linalg.norm(b-a)*1.1)
        cv2.fillConvexPoly(mask,np.array([a,b,b-[0,height],a-[0,height]],np.int32),255)
    return mask


def repair_ice(img,repair,protected):
    """Use a robust local lighting fit only on uniform open ice."""
    x,y,w,h=cv2.boundingRect(repair)
    region=np.s_[max(0,y-16):y+h+16,max(0,x-16):x+w+16]
    mask=repair[region]
    crop=img[region]
    ring=(cv2.dilate(mask,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(23,23)))>mask)&~protected[region]
    samples=crop[ring].astype(np.float32)
    result=img.copy()
    if len(samples)>=100 and np.median(samples)>155:
        yy,xx=np.indices(mask.shape,dtype=np.float32)
        coords=np.stack([np.ones_like(xx),xx/w,yy/h],axis=-1)
        design=coords[ring]
        keep=np.max(abs(samples-np.median(samples,axis=0)),axis=1)<24
        if keep.mean()>=.90:
            coeff=np.linalg.lstsq(design[keep],samples[keep],rcond=None)[0]
            errors=np.max(abs(design@coeff-samples),axis=1)
            if np.percentile(errors,90)<12:
                # Exclude the remaining edge/shadow pixels from the final fit.
                good=errors<9
                coeff=np.linalg.lstsq(design[good],samples[good],rcond=None)[0]
                fill=coords@coeff
                feather=np.minimum(1,cv2.distanceTransform(mask,cv2.DIST_L2,5)/5)[...,None]
                result[region]=np.clip(np.rint(fill*feather+crop*(1-feather)),0,255).astype(np.uint8)
                return result,"opencv_ice_gradient"
    result[region]=cv2.inpaint(crop,mask,5,cv2.INPAINT_TELEA)
    result[repair==0]=img[repair==0]
    return result,"opencv_telea_local"


def prepare_scene(analysis,request,draft,edits,plan):
    if edits.get("binding")!=draft["binding"] or edits.get("checked") is not True:
        raise ValueError("請確認當前 D1 來源、遮罩、骨架及冰刀")
    if draft["flags"]:
        raise ValueError("此幀偵測有疑慮，只提供標註草稿，請換幀")
    img=analysis.image(request["frame"])
    shape=img.shape[:2]
    crop=draft["crop"]
    foot=point(request["foot"],crop)
    joints={name:point(xy,crop) for name,xy in edits["joints"].items()}
    ankle=edits["ankle"]
    if (not set(joints)<=set(JOINT_NAMES) or ankle not in ("l_ankle","r_ankle") or
            not {"neck","l_hip","r_hip",ankle}<=set(joints) or len(joints)<10):
        raise ValueError("骨架不完整，請核對肩頸、髖、承重腳踝與其他標點")
    if np.linalg.norm(np.subtract(foot,joints[ankle]))>.27*(draft["box"][3]-draft["box"][1]):
        raise ValueError("選定的腳踝與冰刀距離過遠")
    body=edit_mask(draft,edits,shape)
    main=max(cv2.findContours(body,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0],key=cv2.contourArea)
    if cv2.pointPolygonTest(main,tuple(foot),True)<-8:
        raise ValueError("冰刀接點與主體遮罩距離過遠")
    stick=[point(p,crop) for p in edits.get("stick",[])]
    if len(stick)!=3 or np.linalg.norm(np.subtract(stick[0],stick[1]))<5 or np.linalg.norm(np.subtract(stick[2],stick[1]))<2:
        raise ValueError("請依序標註球桿握點、轉折和末端")
    if cv2.pointPolygonTest(main,tuple(stick[0]),True)<-15:
        raise ValueError("握點離人物過遠，請核對球桿")
    shaft=np.zeros(shape,np.uint8)
    cv2.polylines(shaft,[np.rint(stick).astype(np.int32)],False,255,3)
    cv2.line(shaft,*np.rint(stick[1:]).astype(np.int32),255,5)
    row=analysis.frames[request["frame"]]
    protected=protected_mask(row,request,shape)>0
    # Preserve manual erasures and holes. Rebuild the cropped premultiplied alpha.
    config=dict(source_foot_px=foot,image_to_ice=request["matrix"],
                player_polygons_px=contours(body),stick_polygons_px=contours(shaft))
    player=prepare_player(img,config)
    alpha=body|shaft
    if np.any(protected & (alpha>0)):
        raise ValueError("來源輪廓碰到保護區，請修正遮罩或改選影格")
    l,t,w,h=cv2.boundingRect(alpha)
    x,y=max(0,l-1),max(0,t-1)
    rect=np.s_[y:t+h+1,x:l+w+1]
    player.origin_px=np.array([x,y])
    player.alpha=alpha[rect].copy()
    player.body_alpha=body[rect].copy()
    player.foreground=img[rect].astype(np.float32)*(player.alpha[...,None]/255.).astype(np.float32)
    repair=cv2.dilate(alpha,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(13,13)))
    for contact in [foot]+[c["point"] for c in draft["contacts"] if c["ankle"]!=ankle]:
        cv2.ellipse(repair,tuple(np.rint(contact).astype(int)),(31,9),0,0,360,255,-1)
    repair[protected]=0
    player.repair=repair
    player.protected=protected
    from clip_review import SIZE
    if not .2<=plan["distance_m"]<=8:
        raise ValueError("成圖的位移須介於 0.2 和 8 公尺")
    try:
        placement=place_player(player,plan["target_m"],SIZE)
    except PlacementError as exc:
        raise ValueError(exc.user_message) from exc
    if not np.allclose(placement.applied_foot_px,plan["target_px"],atol=1e-6,rtol=0):
        raise ValueError("冰刀反投影與戰術板不符")
    bg,method=repair_ice(img,repair,protected)
    tactical={**plan,"source_video":analysis.video.name}
    scene=SimpleNamespace(frame=img,player=player,background=(bg,None),case=request,
                          describe_placement=lambda target:(placement,tactical))
    fixture=dict(source_joints_px=joints,target_joint_offsets_source_px={},
                 source_stick_px=stick,target_stick_offsets_source_px=[[0,0]]*3,
                 support_ankle=ankle, support_skate_note="reviewed draft contact",
                 inferred_source_joints=[name for name,value in joints.items() if value==draft["joints"].get(name)],
                 repair_run=method)
    return scene,fixture,placement


def draft_bundle(folder,scene,fixture,placement):
    # Keep fixed-case code fingerprints unchanged. Adapt only the new draft report.
    _,sheet=build_bundle(folder,scene,fixture,dict(name="input",target_m=placement.target_m.tolist()))
    report_path=folder/"input"/"report.json"
    report=json.loads(report_path.read_text(encoding="utf-8"))
    report["phase"]="5.9"
    report["pose"]["annotation"]="yolo11s_with_manual_edits"
    json_file(report_path,report)
    write_png(folder/"conditions.png",sheet)


def generate(folder,port):
    pack=folder/"input"
    mask=read_image(pack/"redraw-mask.png",mask=True)
    prefix="hockey-draft/"+uuid4().hex
    url=f"http://127.0.0.1:{port}"
    with requests.Session() as session:
        session.trust_env=False
        check_comfy_ready(session,url)
        inputs=[upload(session,url,prefix,name,read_image(pack/name) if name!="redraw-mask.png" else mask)
                for name in ("conditioning-image.png","redraw-mask.png","pose-target.png")]
        graph=pose_workflow(*inputs,prefix,104,.65,.85)
        graph["6"]["inputs"]["text"]=PROMPT
        raw,timing=run_prompt(session,url,graph,folder)
    from prepare_player_redraw import Crop
    metadata=json.loads((pack/"report.json").read_text(encoding="utf-8"))
    x,y,w,_=metadata["crop"]["xywh"]
    crop=Crop(x,y,w)
    baseline=read_image(pack/"opencv.png")
    full=read_image(pack/"redraw-mask-full.png",mask=True)
    edited=paste_refinement(baseline,raw,full,crop)
    checks=validate_pose_output(pack,baseline,edited,full)
    if not checks["changed_from_opencv_pixels"]:
        raise ValueError("重繪結果沒有變化")
    diff=np.clip(cv2.absdiff(edited,baseline).astype(np.uint16)*4,0,255).astype(np.uint8)
    write_png(folder/"comparison.png",contact_sheet(baseline,edited,diff,crop,result_label="Pose redraw",difference_scale=4))
    write_png(folder/"redrawn.png",edited)
    return dict(generation=timing,verification=checks,input_sha256=bundle_digest(pack),
                sha256=sha256((folder/"redrawn.png").read_bytes()).hexdigest())


def job_key(payload):
    # Browser JSON round-trips 1.0 as 1, including the H matrix and joints.
    def normalize(value):
        if isinstance(value,dict):
            return {k:normalize(v) for k,v in value.items()}
        if isinstance(value,list):
            return [normalize(v) for v in value]
        return int(value) if isinstance(value,float) and value.is_integer() else value
    return digest({"payload":normalize(payload),"settings":{**generation_settings(),"prompt":PROMPT},
                   "workflow":"checked-draft-v2","seed":104})


def load_cached(directory,key,scene,fixture,placement,draft):
    stored=json.loads((directory/"result.json").read_text(encoding="utf-8"))
    if (stored["id"]!=key or stored["binding"]!=draft["binding"] or stored["frame"]!=draft["frame"]
            or stored["track_id"]!=draft["track_id"] or stored["target_m"]!=placement.target_m.tolist()
            or len(stored["attempt"])!=32 or any(c not in "0123456789abcdef" for c in stored["attempt"])):
        raise ValueError("生成快取的來源或目標不符")
    folder=directory/stored["attempt"]
    path=folder/"redrawn.png"
    source=json.loads((folder/"source.json").read_text(encoding="utf-8"))
    if (job_key(source["payload"])!=key or source["draft"]!=draft
            or stored["sha256"]!=sha256(path.read_bytes()).hexdigest()):
        raise ValueError("生成快取核對失敗")
    # Rebuild with the current renderer, including the active protection mask.
    with TemporaryDirectory() as temp:
        draft_bundle(Path(temp),scene,fixture,placement)
        pack=Path(temp)/"input"
        if stored["input_sha256"]!=bundle_digest(pack):
            raise ValueError("生成條件已變更，請重新確認輸入版本")
        checks=validate_pose_output(pack,read_image(pack/"opencv.png"),read_image(path),
                                    read_image(pack/"redraw-mask-full.png",mask=True))
        if checks!=stored["verification"] or not checks["changed_from_opencv_pixels"]:
            raise ValueError("成圖驗證紀錄不符")
    return {**stored,"cached":True}


class DraftService:
    def __init__(self, analysis, device, port, root=None):
        self.analysis=analysis
        self.extractor=Extractor(device)
        self.port=port
        self.root=root or ROOT/"output-videos"/"d1-drafts"
        self.worker=ThreadPoolExecutor(max_workers=1)
        self.lock=Lock()
        self.jobs={}

    def prepare(self,payload):
        request=payload["request"]
        result,_=self.analysis.evaluate(request)
        idx=payload["index"]
        if type(idx) is not int or not 0<=idx<len(result["plans"]):
            raise ValueError("請指定有效方案")
        draft=self.extractor.extract(self.analysis,request)
        scene,fixture,placement=prepare_scene(self.analysis,request,draft,payload["edits"],result["plans"][idx])
        return scene,fixture,placement,draft

    def preview(self,payload):
        scene,_,placement,_=self.prepare(payload)
        image=composite(scene.background[0],scene.player,placement)
        _,report=placement_report(scene.frame,image,scene.player,placement)
        return image,report

    def submit(self,payload):
        key=job_key(payload)
        with self.lock:
            if key in self.jobs:
                return key
            if any(not job.done() for job in self.jobs.values()):
                raise ValueError("已有草稿生成中，請等待完成")
            scene,fixture,placement,draft=self.prepare(payload)
            directory=self.root/key
            def run():
                result=directory/"result.json"
                if result.is_file():
                    return load_cached(directory,key,scene,fixture,placement,draft)
                folder=directory/uuid4().hex
                folder.mkdir(parents=True)
                json_file(folder/"source.json",dict(draft=draft,payload=payload))
                draft_bundle(folder,scene,fixture,placement)
                record=dict(id=key,attempt=folder.name,frame=draft["frame"],track_id=draft["track_id"],
                            target_m=placement.target_m.tolist(),seed=104,binding=draft["binding"],
                            contact_status="not_verified",cached=False,**generate(folder,self.port))
                temporary=folder/"complete.json"
                json_file(temporary,record)
                temporary.replace(result)
                return record
            self.jobs[key]=self.worker.submit(run)
            return key

    def status(self,key):
        with self.lock:
            job=self.jobs.get(key)
            if job is None:
                raise ValueError("找不到草稿工作")
            if not job.done():
                return {"id":key,"state":"running"}
            if job.exception():
                del self.jobs[key]
                return {"id":key,"state":"failed","error":str(job.exception())}
            return {"state":"ready",**job.result()}

    def image(self,key):
        data=self.status(key)
        if data["state"]!="ready":
            raise ValueError("成圖尚未就緒")
        content=(self.root/key/data["attempt"]/"redrawn.png").read_bytes()
        if sha256(content).hexdigest()!=data["sha256"]:
            raise ValueError("成圖與工作紀錄不同")
        return content

    def contact(self,key,xy):
        """An optional local measurement. No decision is written to the review archive."""
        self.image(key)
        data=self.status(key)
        path=self.root/key/data["attempt"]/"source.json"
        payload=json.loads(path.read_text(encoding="utf-8"))["payload"]
        if job_key(payload)!=key:
            raise ValueError("成圖與來源設定不同")
        result,_=self.analysis.evaluate(payload["request"])
        target=result["plans"][payload["index"]]["target_px"]
        size=self.analysis.frames[data["frame"]]["size"]
        measurement=measure_contact(xy,target,np.asarray(result["image_to_ice"]),size)
        if not measurement:
            raise ValueError("請點選生成圖上的冰刀")
        return dict(id=key,sha256=data["sha256"],expected_px=target,measurement=measurement)
