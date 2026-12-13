"""Fixed diagnostic clips for D1 drafts. No inference results are human approvals."""
import argparse
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import json

import cv2
import numpy as np

from clip_review import Analysis
from clip_studio import Studio
from defense_review import blade_case
from draft_render import prepare_scene, draft_bundle
from player_draft import Extractor, VERSION, WEIGHTS
from prepare_player_redraw import json_file
from what_if import ROOT, composite, mask_from_polygons, placement_report, write_png


CASES = {
    "snapshot": [(150,4),(592,32),(12,2),(827,64),(829,56),(397,17),(506,26),
                 (13,2),(828,64),(600,32),(162,4)],
    "edvinsson": [(192,20)],
    "ferris": [(48,14)],
}


def compare(draft,mask,fixture):
    case=json.loads((ROOT/fixture["case"]).read_text(encoding="utf-8"))
    ref=mask_from_polygons(mask.shape,case["player_polygons_px"])
    visible={k:p for k,p in fixture["source_joints_px"].items() if k not in fixture["inferred_source_joints"]}
    tolerance=.1*(draft["box"][3]-draft["box"][1])
    differences={name:dist(p,draft["joints"][name]) if name in draft["joints"] else None
                 for name,p in visible.items()}
    contact=blade_case(case)["source_foot_px"]
    return dict(mask_iou=cv2.countNonZero(mask&ref)/cv2.countNonZero(mask|ref),
                blade_reference_px=contact,first_contact_error_px=dist(contact,draft["contacts"][0]["point"])
                if draft["contacts"] else None, joint_distances_px=differences,within_px=tolerance,
                within=sum(v is not None and v<=tolerance for v in differences.values()),total=len(visible))


def example_506(analysis,draft):
    if (draft["frame_sha256"]!="c1aeb21b127abedfe42d627b95a2640e1797e17d82484abdcca469fa0aed8e3a"
            or draft["box"]!=[729.5,429,815.5,583] or draft["flags"]):
        raise ValueError("第 506 幀與示例來源不符")
    query=dict(frame=506,track_id=26,run_id=analysis.run_id,matrix=analysis.frames[506]["image_to_ice"],
               foot=[793,580],puck=[791,413.625],use_hint=True,confirmed=False,shot_confirmed=False,
               targets=[[41.15,13.3],[40.9,13.4]])
    analysis.evaluate({**query,"confirmed":True})
    edits=dict(binding=draft["binding"],joints={**draft["joints"],"l_wrist":[780,501]},
               ankle="r_ankle",stick=[[801,509],[876,550],[889,538]],checked=False,
               strokes=[dict(width=10,add=False,points=[[778,418],[801,418]])])
    return dict(request=query,index=0,edits=edits)


def preflight(analysis,draft,fixtures,output):
    """Check both target plans without submitting GPU generation or editing source cases."""
    frame=draft["frame"]
    if frame==506:
        example=example_506(analysis,draft)
        json_file(output/"example-506.json",example)
        query=example["request"]
        edits=example["edits"]
    else:
        profile=Studio(analysis,8191).profiles[frame]
        fixture=fixtures[f"frame{frame}"]
        query=dict(profile,run_id=analysis.run_id,shot_confirmed=False)
        edits=dict(binding=draft["binding"],ankle=fixture["support_ankle"],joints=draft["joints"],
                   stick=fixture["source_stick_px"])
    query={**query,"confirmed":True}
    plans=analysis.evaluate(query)[0]["plans"]
    rows=[]
    for letter,plan in zip("AB",plans):
        try:
            scene,fixture,placement=prepare_scene(analysis,query,draft,{**edits,"checked":True},plan)
        except ValueError as error:
            rows.append(dict(plan=letter,status="blocked",reason=str(error)))
            continue
        preview=composite(scene.background[0],scene.player,placement)
        _,report=placement_report(scene.frame,preview,scene.player,placement)
        with TemporaryDirectory() as temp:
            draft_bundle(Path(temp),scene,fixture,placement)
        write_png(output/f"preview-{frame}-{letter}.png",preview)
        rows.append(dict(plan=letter,status="prepared",method=fixture["repair_run"],**report))
    return rows


def diagnose(path,output,device):
    output.mkdir(parents=True,exist_ok=False)
    fixtures=json.loads((ROOT/"player_redraw_cases.json").read_text(encoding="utf-8"))["fixtures"]
    model=Extractor(device)
    rows,tiles=[],[]
    for name,cases in CASES.items():
        analysis=Analysis(path/name)
        for frame,track in cases:
            info=analysis.frames[frame]
            actor=next(t for t in info["tracks"] if t["id"]==track)
            row=dict(analysis=name,frame=frame,track_id=track,run_id=analysis.run_id)
            image=analysis.image(frame).copy()
            l,t,r,b=map(round,actor["box"])
            side=max(r-l,b-t)
            x,y=max(0,(l+r)//2-side),max(0,(t+b)//2-side)
            w=h=2*side
            start=perf_counter()
            try:
                draft=model.extract(analysis,row)
            except ValueError as error:
                if "yolo11s-" in str(error):
                    raise
                row.update(state="blocked",reason=str(error),ms=(perf_counter()-start)*1000)
            else:
                row.update(ms=(perf_counter()-start)*1000,state="flagged" if draft["flags"] else "draft",
                           flags=draft["flags"],scores=draft["scores"],binding=draft["binding"],
                           contacts=draft["contacts"],keypoints=len(draft["joints"]))
                json_file(output/f"{name}-{frame}-{track}.json",draft)
                if name=="snapshot" and frame in (150,506,592):
                    row["previews"]=preflight(analysis,draft,fixtures,output)
                x,y,w,h=draft["crop"]
                mask=mask_from_polygons(image.shape[:2],draft["body"])
                if name=="snapshot" and f"frame{frame}" in fixtures:
                    row["comparison"]=compare(draft,mask,fixtures[f"frame{frame}"])
                image[mask>0]=.6*image[mask>0]+np.array([65,95,5])
                joints=draft["joints"]
                for a,c in draft["limbs"]:
                    if a in joints and c in joints:
                        cv2.line(image,tuple(map(round,joints[a])),tuple(map(round,joints[c])),(40,80,180),2)
                for p in joints.values():
                    cv2.circle(image,tuple(map(round,p)),2,(0,210,255),-1)
                for item in draft["contacts"]:
                    cv2.circle(image,tuple(map(round,item["point"])),4,(200,0,200),2)
            cv2.rectangle(image,(l,t),(r,b),(255,130,30),1)
            tile=np.zeros((270,240,3),np.uint8)
            crop=image[y:y+h,x:x+w]
            resized=cv2.resize(crop,None,fx=240/max(crop.shape[:2]),fy=240/max(crop.shape[:2]))
            tile[:resized.shape[0],:resized.shape[1]]=resized
            label=f"{name} {frame}/{track} {row['state']}"
            cv2.putText(tile,label,(4,260),cv2.FONT_HERSHEY_SIMPLEX,.47,(240,240,240),1,cv2.LINE_AA)
            tiles.append(tile)
            print(label,round(row["ms"]),row.get("flags",row.get("reason")),flush=True)
            rows.append(row)
    tiles.extend([np.zeros_like(tiles[0])]*(-len(tiles)%4))
    write_png(output/"overview.png",np.vstack([np.hstack(tiles[i:i+4]) for i in range(0,len(tiles),4)]))
    json_file(output/"metrics.json",dict(version=VERSION,device=device,weights=WEIGHTS,rows=rows))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("analysis_root",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--device",default="cpu")
    args=parser.parse_args()
    diagnose(args.analysis_root,args.output,args.device)
