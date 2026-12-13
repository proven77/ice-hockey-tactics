"""Evaluate on existing per-frame analyses, preserving raw detector measurements."""
import argparse
from hashlib import sha256
import json
from math import dist
from pathlib import Path

import cv2
import numpy as np

from clip_review import Analysis, SIZE
from replay_assist import inspect_puck, puck_suggestion, transfer


def summarize(errors):
    return {"count":len(errors), "median_px":float(np.median(errors)) if errors else None,
            "p95_px":float(np.percentile(errors,95)) if errors else None}


def evaluate(directory):
    a = Analysis(directory)
    cap = cv2.VideoCapture(str(a.video))
    gaps, raw, filtered = [], [], []
    if a.start:
        cap.set(cv2.CAP_PROP_POS_FRAMES,a.start)
    try:
        for i, row in a.frames.items():
            ok,frame = cap.read()
            if not ok or sha256(frame.tobytes()).hexdigest()!=row["frame_sha256"]:
                raise ValueError(f"Unexpected frame {i}")
            draft = puck_suggestion(a.frames,i,a.fps,SIZE,holdout=True)
            if draft is None:
                continue
            hint = inspect_puck(frame,draft)
            if row["puck_px"] is None:
                gaps.append({"frame":i,"draft":draft,"hint":hint})
            else:
                raw.append(dist(draft["point"],row["puck_px"]))
                if hint:
                    filtered.append(dist(hint["point"],row["puck_px"]))
    finally:
        cap.release()
    trials = []
    for ex in a.info()["examples"]:
        i = ex["frame"]
        for offset in (-1,1,3,5):
            j = i+offset
            if j not in a.frames:
                continue
            try:
                result = transfer(a.image(i),a.image(j),a.frames[i],a.frames[j],ex["matrix"],ex["posts"])
                trials.append({"source":i,"frame":j,"result":result})
            except ValueError as exc:
                trials.append({"source":i,"frame":j,"error":str(exc)})
    return {"run_id":a.run_id,"video":a.video.name,"frames":len(a.frames),"gaps":gaps,
            "detector_holdout_only":{"linear":summarize(raw),"visual_gate":summarize(filtered)},
            "transfers":trials}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("analysis",nargs="+",type=Path)
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    rows=[evaluate(directory) for directory in args.analysis]
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf-8")
    for row in rows:
        print(row["video"],row["frames"],row["detector_holdout_only"],[x["frame"] for x in row["gaps"] if x["hint"]])
