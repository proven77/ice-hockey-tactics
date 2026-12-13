"""Offline, shuffled skate comparison. Never updates human decisions or image caches."""
import argparse
import json
import random
import time
from pathlib import Path

import cv2
import numpy as np

from defense_review import Review, blade_case
from prepare_player_redraw import build_bundle
from what_if import ROOT, filesystem_path, project
from verify_review_archive import CASES


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def prepare(folder, seed, version_spec=None):
    folder.mkdir(parents=True, exist_ok=False)
    samples = {}
    for frame, (file, repair) in CASES.items():
        case = json.loads((ROOT / file).read_text(encoding="utf-8"))
        if version_spec:
            if frame != 592:
                continue
            case = blade_case(case)
        review = Review(case, ROOT / "output-videos" / repair, 1)
        try:
            review.enable_redraw()
            review.enable_archive(spec=version_spec)
            samples[str(frame)] = (review.frame, case["source_foot_px"])
            for name in review.archive.entries:
                item = review.archive.load(name)
                report = item["report"]
                generated = cv2.imdecode(np.frombuffer(item["image_bytes"], np.uint8), cv2.IMREAD_COLOR)
                samples[name + "/preview"] = (item["preview"], report["expected_contact_px"])
                samples[name + "/redraw"] = (generated, report["expected_contact_px"])
                placement, _ = review.describe_placement(report["target_m"])
                save(folder / (name + ".json"), dict(frame=frame, scale=placement.scale,
                     H=case["image_to_ice"], target_m=report["target_m"], expected=report["expected_contact_px"],
                     source=case["source_foot_px"], binding_hash=item["binding_hash"]))
        finally:
            review.worker.shutdown()
    rng = random.Random(seed)
    index = []
    for n in (1, 2):
        keys = list(samples)
        rng.shuffle(keys)
        tiles = []
        for key in keys:
            image, xy = samples[key]
            x, y = np.rint(xy).astype(int) - [32 + rng.randint(-6, 6), 27 + rng.randint(-5, 5)]
            tile = np.zeros((240, 360, 3), np.uint8)
            tile[10:210, 20:340] = cv2.resize(image[y:y+40, x:x+64], (320, 200), interpolation=cv2.INTER_NEAREST)
            for i in range(0, 64, 5):
                u = 22 + i*5
                tile[210:215, u] = 255
                cv2.putText(tile, str(i), (u-6, 228), 0, .32, (200,)*3)
            for i in range(0, 40, 5):
                v = 12 + i*5
                tile[v, 15:20] = 255
                cv2.putText(tile, str(i), (0, v+3), 0, .32, (200,)*3)
            cv2.putText(tile, str(len(index)+1), (340, 26), 0, .42, (0, 220, 255))
            index.append(dict(key=key, origin=[int(x), int(y)]))
            tiles.append(tile)
        if len(tiles) % 2:
            tiles.append(np.zeros_like(tiles[0]))
        sheet = np.vstack([np.hstack(tiles[i:i+2]) for i in range(0, len(tiles), 2)])
        (folder / f"pass-{n}.png").write_bytes(cv2.imencode(".png", sheet)[1].tobytes())
    save(folder / "key.json", index)
    save(folder / "points.json", [None] * len(index))


def score(folder):
    read = lambda name: json.loads((folder / name).read_text(encoding="utf-8"))
    key, points = read("key.json"), read("points.json")
    if len(points) != len(key):
        raise ValueError("Need one local point or null per tile")
    groups = {}
    for item, point in zip(key, points):
        group = groups.setdefault(item["key"], [])
        if point is not None:
            p = np.asarray(point, dtype=float)
            if p.shape != (2,) or not np.isfinite(p).all() or (p < 0).any() or (p >= [64, 40]).any():
                raise ValueError("Point is outside its tile")
            group.append(p + item["origin"])
    rows = []
    for path in sorted(folder.glob("frame*.json")):
        meta = read(path.name)
        names = [str(meta["frame"]), path.stem+"/preview", path.stem+"/redraw"]
        row = dict(id=path.stem, binding_hash=meta["binding_hash"], status="unreadable")
        rows.append(row)
        if not all(len(groups[name]) == 2 for name in names):
            continue
        source, preview, redraw = [np.mean(groups[name], axis=0) for name in names]
        estimated = (source - meta["source"]) * meta["scale"]
        H = np.array(meta["H"])
        row["repeat_px"] = [float(np.linalg.norm(np.subtract(*groups[name]))) for name in names]
        if max(row["repeat_px"]) > 4:
            row["status"] = "inconsistent_marks"
            continue
        row.update(status="estimated",
                   source_delta_px=(source-meta["source"]).tolist(), predicted_preview_delta_px=estimated.tolist(),
                   preview_delta_px=(preview-meta["expected"]).tolist(), redraw_delta_px=(redraw-meta["expected"]).tolist(),
                   redraw_minus_preview_px=(redraw-preview).tolist(),
                   preview_error_m=float(np.linalg.norm(project(H,preview)-meta["target_m"])),
                   redraw_error_m=float(np.linalg.norm(project(H,redraw)-meta["target_m"])))
    save(folder / "diagnosis.json", {"method": "two_shuffled_visual_estimates_not_acceptance", "results": rows})
    print(json.dumps(rows, indent=2))


def compare(folder, generate):
    """Rebuild all conditioning packs. Optionally request just the two goal comparisons."""
    for frame, (file, repair) in CASES.items():
        case = blade_case(json.loads((ROOT / file).read_text(encoding="utf-8")))
        review = Review(case, ROOT / "output-videos" / repair, 8191)
        try:
            review.enable_redraw()
            for path in sorted(folder.glob(f"frame{frame}-new-*.json")):
                meta = json.loads(path.read_text(encoding="utf-8"))
                target = meta["target_m"]
                dest = folder / "blade-v2"
                dest.mkdir(exist_ok=True)
                if not generate:
                    build_bundle(dest, review, review.redraw.fixture, dict(name=path.stem, target_m=target))
                    print("Prepared", path.stem, flush=True)
                elif frame == 592:
                    job = review.redraw.submit(target)
                    while job["state"] in ("queued", "running"):
                        time.sleep(2)
                        job = review.redraw.get(job["id"])
                    if job["state"] != "ready":
                        raise RuntimeError(job.get("error", job["state"]))
                    out = dest / path.stem / "generated"
                    out.mkdir()
                    (out / "what-if.png").write_bytes(review.redraw.image(job["id"]))
                    save(out / "report.json", {**job["report"], "anchor_version": case["anchor_version"]})
                    print(path.stem, job["report"]["verification"], job["report"]["ready_seconds"], flush=True)
        finally:
            review.worker.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["prepare", "score", "compare", "generate"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--seed", type=int, default=55)
    parser.add_argument("--v2-spec", type=Path, help="Compare corrected goal images with their own manifest")
    args = parser.parse_args()
    if args.mode == "prepare":
        prepare(args.folder, args.seed, args.v2_spec)
    elif args.mode == "score":
        score(args.folder)
    else:
        compare(filesystem_path(args.folder), args.mode == "generate")
