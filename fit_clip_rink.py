"""Refine an existing NHL end-zone homography with manually sampled circles and goal line."""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

from clip_review import Analysis, SIZE, pair
from what_if import project


def refine(initial, notes, side, size):
    """Use two faceoff circles; never fit the posts or the four held-out points."""
    if side not in ("left", "right"):
        raise ValueError("Specify left or right goal")
    H = np.asarray(initial, dtype=float)
    if H.shape != (3,3) or not np.isfinite(H).all() or abs(H[2,2]) < 1e-9 or np.linalg.matrix_rank(H) != 3:
        raise ValueError("A usable initial fit is required")
    circles, centers = notes["circles"], notes["centers"]
    line, test = notes["line"], notes["holdout"]
    if (len(circles)!=2 or len(centers)!=2 or min(map(len,circles))<6
            or len(line)<2 or len(test)!=4):
        raise ValueError("Need two centers, >=6 samples per circle, >=2 goal-line and 4 held-out points")
    samples = [*centers, *circles[0], *circles[1], *line, *test]
    if len({tuple(pair(p,size,"sample")) for p in samples}) != len(samples):
        raise ValueError("Repeated calibration or validation point")
    x = (169 if side=="right" else 31)*.3048
    expected = np.array([[x,20.5*.3048],[x,64.5*.3048]])
    goal_x = SIZE[0]-11*.3048 if side=="right" else 11*.3048

    def residual(parameters):
        m = np.append(parameters,1).reshape(3,3)
        errors = []
        for j, ring in enumerate(circles):
            errors.extend((project(m,centers[j])-expected[j])*3)
            errors.extend(np.linalg.norm(project(m,p)-expected[j])-4.572 for p in ring)
        errors.extend((project(m,p)[0]-goal_x)*2 for p in line)
        return errors

    fit = least_squares(residual,(H/H[2,2]).ravel()[:8],x_scale="jac",loss="soft_l1",f_scale=.12)
    m = np.append(fit.x,1).reshape(3,3)
    if not fit.success or np.linalg.matrix_rank(m)!=3 or np.linalg.matrix_rank(fit.jac)!=8:
        raise ValueError("Could not refine calibration")
    checks = [float(np.linalg.norm(project(m,p)-expected[j//2])-4.572) for j,p in enumerate(test)]
    return {"matrix":m.tolist(),"holdout_radial_errors_m":checks,"max_abs_radial_error_m":max(map(abs,checks))}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("analysis",type=Path)
    parser.add_argument("annotation",type=Path)
    args=parser.parse_args()
    dataset=Analysis(args.analysis)
    annotation=json.loads(args.annotation.read_text(encoding="utf-8"))
    frame=dataset.frames[annotation["frame"]]
    if frame["frame_sha256"] != annotation["frame_sha256"]:
        parser.error("Annotation belongs to a different image")
    report=refine(frame["image_to_ice"],annotation["calibration_notes"],annotation["side"],frame["size"])
    print(json.dumps(report,indent=2))
