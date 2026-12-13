"""Extract an image-bound D1 silhouette and COCO pose on demand."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from threading import Lock

import cv2
import numpy as np

from prepare_player_redraw import JOINT_NAMES, LIMBS
from what_if import ROOT

WEIGHTS = {
    "seg":"1caa81c0195412efa411b632bcfb8c184939dddb6ae41f6a80c41b211ff257c3",
    "pose":"1060bda4a27012060eca246f9b2adeea22eabb045a1e58f8d229be29b7ebc2ba",
}
COCO = ("nose","l_eye","r_eye","l_ear","r_ear","l_shoulder","r_shoulder","l_elbow","r_elbow",
        "l_wrist","r_wrist","l_hip","r_hip","l_knee","r_knee","l_ankle","r_ankle")
VERSION = "d1-yolo11s-v1"


def digest(data):
    return sha256(json.dumps(data,sort_keys=True,allow_nan=False,separators=(",",":")).encode()).hexdigest()


def iou(a,b):
    a,b = np.asarray(a),np.asarray(b)
    area = np.maximum(0,np.minimum(a[2:],b[2:])-np.maximum(a[:2],b[:2])).prod()
    return float(area / max(1,(a[2:]-a[:2]).prod()+(b[2:]-b[:2]).prod()-area))


def match(box, candidates, label):
    ranked = sorted(((iou(box,b),i) for i,b in enumerate(candidates)),reverse=True)
    if not ranked or ranked[0][0]<.45:
        raise ValueError(label+"與 D1 追蹤框不符，請換幀")
    if len(ranked)>1 and ranked[0][0]-ranked[1][0]<.08:
        raise ValueError(label+"有多個相近候選，請改選清楚的影格")
    return ranked[0][1],ranked[0][0]


def contours(mask):
    shapes,_ = cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    return [cv2.approxPolyDP(p,.7,True).reshape(-1,2).tolist() for p in shapes if cv2.contourArea(p)>=6]


def contact_candidates(mask,joints,box):
    # The lower silhouette is a proposal, not proof of the load-bearing foot.
    h = box[3]-box[1]
    yy,xx = np.nonzero(mask)
    output = []
    for name in ("l_ankle","r_ankle"):
        if name not in joints:
            continue
        x,y = joints[name]
        region = (abs(xx-x)<=.125*h)&(yy>=y)&(yy<=y+.23*h)
        if not region.any():
            continue
        lowest = int(yy[region].max())
        edge = xx[region & (yy>=lowest-max(1,round(.018*h)))]
        output.append({"ankle":name,"point":[float(np.median(edge)),lowest]})
    return sorted(output,key=lambda c:c["point"][1],reverse=True)


class Extractor:
    def __init__(self, device="cpu"):
        self.device = device
        self.models = {}
        self.lock = Lock()
        self.cache = {}

    def _load(self):
        if self.models:
            return
        paths = {k:ROOT/"models"/f"yolo11s-{k}.pt" for k in WEIGHTS}
        for k,path in paths.items():
            if not path.is_file() or sha256(path.read_bytes()).hexdigest()!=WEIGHTS[k]:
                raise ValueError(f"需要指定版本的 {path.name}，請參閱 TACTICS_PLAYER_DRAFT.md")
        os.environ.setdefault("YOLO_CONFIG_DIR",str(ROOT/"all-runs"/"ultralytics-config"))
        (ROOT/"all-runs"/"ultralytics-config").mkdir(parents=True,exist_ok=True)
        os.environ.setdefault("YOLO_OFFLINE","True")
        from ultralytics import YOLO
        self.models = {k:YOLO(str(path)) for k,path in paths.items()}

    def extract(self,analysis,body):
        i,k=body["frame"],body["track_id"]
        if body.get("run_id")!=analysis.run_id or type(i) is not int or type(k) is not int or i not in analysis.frames:
            raise ValueError("來源分析版本或影格不符")
        row=analysis.frames[i]
        actor=next((p for p in row["tracks"] if p["id"]==k),None)
        if not actor:
            raise ValueError("找不到指定的 D1")
        box=actor["box"]
        x1,y1,x2,y2=box
        width,height=row["size"]
        if y2-y1<64 or min(x1,y1,width-x2,height-y2)<2:
            raise ValueError("球員高度不足 64 px 或遭畫面裁切，請換幀")
        key=(analysis.run_id,i,k)
        with self.lock:
            if key not in self.cache:
                self._load()
                data=self._infer(analysis.image(i),box,row["tracks"],k)
                data.update(version=VERSION,frame=i,track_id=k,run_id=analysis.run_id,
                            frame_sha256=row["frame_sha256"],box=box,weights=WEIGHTS,device=self.device)
                data["binding"]=digest(data)
                if len(self.cache)>=64:
                    self.cache.pop(next(iter(self.cache)))
                self.cache[key]=data
            return deepcopy(self.cache[key])

    def _infer(self,image,box,tracks,track):
        l,t,r,b=box
        side=max(r-l,b-t)
        x=max(0,int((l+r)/2-side))
        y=max(0,int((t+b)/2-side))
        roi=image[y:int((t+b)/2+side),x:int((l+r)/2+side)]
        results={}
        scores={}
        boxes={}
        for kind,model in self.models.items():
            result=model.predict(roi,imgsz=640,classes=[0],conf=.12,device=self.device,
                                 verbose=False,retina_masks=True)[0]
            candidates=result.boxes.xyxy.cpu().numpy()+[x,y,x,y]
            index,overlap=match(box,candidates,"人物遮罩" if kind=="seg" else "姿態")
            results[kind]=(result,index)
            boxes[kind]=candidates[index]
            scores[kind]={"iou":overlap,"confidence":float(result.boxes.conf[index]),"count":len(candidates)}
        seg,si=results["seg"]
        pose,pi=results["pose"]
        if seg.masks is None or pose.keypoints is None:
            raise ValueError("缺少人物遮罩或姿態")
        mask=np.zeros(image.shape[:2],np.uint8)
        mask[y:y+roi.shape[0],x:x+roi.shape[1]]=(seg.masks.data[si].cpu().numpy()>.5).astype(np.uint8)*255
        polygons=contours(mask)
        if not polygons:
            raise ValueError("分割遮罩為空")
        joints,confidence={},{}
        for name,(u,v,c) in zip(COCO,pose.keypoints.data[pi].cpu().numpy()):
            confidence[name]=round(float(c),4)
            if c>=.5 and u>0 and v>0:
                joints[name]=[round(float(u)+x,2),round(float(v)+y,2)]
        if all(name in joints for name in ("l_shoulder","r_shoulder")):
            joints["neck"]=np.mean([joints["l_shoulder"],joints["r_shoulder"]],axis=0).tolist()
        flags=[]
        if iou(boxes["seg"],boxes["pose"])<.75 or boxes["seg"][1]<t-.18*(b-t):
            flags.append("遮罩與骨架範圍不同，可能合併多人")
        for actor in tracks:
            if actor["id"]==track:
                continue
            a,c,d,e=np.rint(actor["box"]).astype(int)
            if np.count_nonzero(mask[max(0,c):e,max(0,a):d])>.08*np.count_nonzero(mask):
                flags.append("遮罩與其他追蹤框重疊")
                break
        if min(scores[k]["confidence"] for k in scores)<.45:
            flags.append("模型信心不足")
        if sum(name in joints for name in COCO[5:])<9 or "neck" not in joints:
            flags.append("可辨識關節不足")
        candidates=contact_candidates(mask,joints,box)
        if not candidates:
            flags.append("沒有可核對的冰刀候選")
        return dict(crop=[x,y,roi.shape[1],roi.shape[0]],scores=scores,body=polygons,
                    joints=joints,confidence=confidence,contacts=candidates,flags=flags,
                    limbs=[[JOINT_NAMES[a],JOINT_NAMES[b]] for a,b in LIMBS])
