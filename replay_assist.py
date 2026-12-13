"""Bounded, inspectable suggestions for the clip reviewer. Never write detections."""
from math import dist

import cv2
import numpy as np

from what_if import project, RINK_CORNER_RADIUS_M


def puck_suggestion(frames, index, fps, rink_size, *, holdout=False):
    """Only bridge a short gap when both endpoints and a supporting neighbour agree."""
    frame = frames[index]
    if not holdout and frame["puck_px"] is not None:
        return None
    if not np.isfinite(fps) or fps <= 0:
        return None

    def observed(i):
        return i != index and i in frames and frames[i]["puck_px"] is not None

    left = next((i for i in (index-1,index-2) if observed(i)), None)
    right = next((i for i in (index+1,index+2) if observed(i)), None)
    if left is None or right is None or right-left > 3 or (right-left)/fps > .101:
        return None
    size = frame["size"]
    scale = size[0]/1920
    xy = {}
    for i in range(left, right+1):
        row = frames[i]
        if row["size"] != size or row["image_to_ice"] is None:
            return None
        if observed(i):
            xy[i] = np.array(row["puck_px"], dtype=float)
    delta = (xy[right]-xy[left])/(right-left)
    if np.linalg.norm(delta)*fps > 1750*scale:
        return None
    support = []
    for i, anchor in ((left-1,left),(right+1,right)):
        if observed(i) and frames[i]["size"] == size:
            predicted = xy[anchor] + (i-anchor)*delta
            if dist(predicted, frames[i]["puck_px"]) > 10*scale:
                return None
            support.append(i)
    if not support:
        return None
    point = xy[left] + (index-left)*delta
    try:
        for i, pixel in [(left,xy[left]), (index,point), (right,xy[right])]:
            projected = project(np.asarray(frames[i]["image_to_ice"]),pixel)
            radius = RINK_CORNER_RADIUS_M
            center = np.clip(projected,radius,np.array(rink_size)-radius)
            if np.linalg.norm(projected-center)>radius:
                return None
    except ValueError:
        return None
    return {"method":"short_gap_linear_px","point":point.tolist(),
            "endpoints":[left,right],"support":support,"gap_frames":right-left-1}


def inspect_puck(frame, candidate):
    """A separate visual gate. Strong stick contact can intentionally suppress a hint."""
    x,y = np.rint(candidate["point"]).astype(int)
    scale = frame.shape[1]/1920
    r = max(10, round(20*scale))
    if x<r or y<r or x+r>=frame.shape[1] or y+r>=frame.shape[0]:
        return None
    patch = cv2.cvtColor(frame[y-r:y+r+1,x-r:x+r+1],cv2.COLOR_BGR2GRAY)
    k = max(2,round(4*scale))
    background = float(np.median(patch))
    contrast = background - float(patch[r-k:r+k+1,r-k:r+k+1].min())
    if contrast<42:
        return None
    mask = (patch < background-contrast*.25).astype(np.uint8)
    _,_,stats,centers = cv2.connectedComponentsWithStats(mask)
    matches = []
    for (_,_,width,height,area), center in zip(stats[1:],centers[1:]):
        if (3*scale <= width <= 18*scale and 2*scale <= height <= 12*scale and
                8*scale**2 <= area <= 135*scale**2 and np.linalg.norm(center-r)<=5*scale):
            matches.append((center-r+[x,y]).tolist())
    if len(matches)!=1:
        return None
    return {**candidate, "method":"gap_and_dark_component_v1", "component_px":matches[0],
            "contrast":contrast}


def transfer(source, target, before, after, matrix, posts):
    """Map target pixels back to the confirmed frame using bidirectional optical flow."""
    if source.shape != target.shape:
        raise ValueError("影格大小不同")
    h,w = source.shape[:2]
    if w < 480:
        raise ValueError("影格解析度不足，請人工校正")
    def mask(row):
        result = np.full((h,w),255,np.uint8)
        result[:int(h*.22)] = 0
        result[int(h*.91):] = 0
        for actor in row["tracks"]:
            l,t,r,b = map(int, actor["box"])
            cv2.rectangle(result,(l-12,t-12),(r+12,b+12),0,-1)
        return result

    a,b = [cv2.cvtColor(img,cv2.COLOR_BGR2GRAY) for img in (source,target)]
    x = cv2.goodFeaturesToTrack(a, 1200, .002, 10, mask=mask(before), blockSize=7)
    if x is None or len(x)<20:
        raise ValueError("固定特徵不足")
    opts = dict(winSize=(25,25),maxLevel=3)
    y, ok, err = cv2.calcOpticalFlowPyrLK(a,b,x,None,**opts)
    back, ok2, _ = cv2.calcOpticalFlowPyrLK(b,a,y,None,**opts)
    x,y,back = [v.reshape(-1,2) for v in (x,y,back)]
    keep = (ok.ravel()>0) & (ok2.ravel()>0) & (err.ravel()<16) & (np.linalg.norm(x-back,axis=1)<1)
    keep &= (y>=0).all(axis=1) & (y<[w,h]).all(axis=1)
    x,y = x[keep], y[keep]
    still = mask(after)[y[:,1].astype(int), y[:,0].astype(int)]>0
    x,y = x[still], y[still]
    if len(x)<20:
        raise ValueError("可追蹤特徵不足，可能有剪接或遮擋")
    # Withhold every fifth correspondence before fitting.
    test = np.arange(len(x))%5==0
    T, inliers = cv2.findHomography(y[~test],x[~test],cv2.RANSAC,2.5)
    if T is None or not np.isfinite(T).all() or np.linalg.matrix_rank(T)<3:
        raise ValueError("無法估計鏡頭運動")
    fraction = float(inliers.mean())
    accepted = y[~test][inliers.ravel()>0]
    area = cv2.contourArea(cv2.convexHull(accepted))/(w*h)
    residual = np.linalg.norm(cv2.perspectiveTransform(y[test,None,:],T)[:,0]-x[test],axis=1)
    median = float(np.median(residual))
    if len(accepted)<15 or fraction<.65 or area<.05 or not np.isfinite(median) or median>2.5:
        raise ValueError("鏡頭追蹤分布或留出誤差不合格，請人工校正")
    H = np.asarray(matrix,dtype=float)
    if H.shape!=(3,3) or not np.isfinite(H).all() or np.linalg.matrix_rank(H)<3:
        raise ValueError("來源校正矩陣無效")
    mapped = H @ T
    if abs(mapped[2,2])<1e-9:
        raise ValueError("目標校正無效")
    new_posts = None
    if posts is not None:
        pixels = np.asarray(posts,dtype=float)
        if pixels.shape!=(2,2) or not np.isfinite(pixels).all() or (pixels<0).any() or (pixels>=[w,h]).any():
            raise ValueError("來源門柱格式錯誤")
        candidate = np.array([project(np.linalg.inv(T),p) for p in pixels])
        if (candidate>=0).all() and (candidate<[w,h]).all():
            new_posts = candidate.tolist()
    return {"matrix":(mapped/mapped[2,2]).tolist(),"posts":new_posts,
            "inliers":len(accepted),"fraction":fraction,"holdout_median_px":median,
            "holdout_count":int(test.sum()),"area_fraction":area}
