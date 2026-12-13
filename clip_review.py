"""Local geometry review with optional, explicitly requested ComfyUI images."""
import argparse
import csv
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from math import dist, isfinite
from pathlib import Path
from functools import lru_cache
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import urlsplit

import cv2
import numpy as np

from shot_lane import DefenseMeasurement
from replay_assist import inspect_puck, puck_suggestion, transfer
from tactical_animation import animation_info, write_animation
from what_if import ROOT, RINK, RINK_CORNER_RADIUS_M, TacticalViewConverter, project, rink_frame


SIZE = TacticalViewConverter(RINK).size_m


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def pair(value, bounds, label):
    p = np.asarray(value, dtype=float)
    if p.shape != (2,) or not np.isfinite(p).all() or (p < 0).any() or (p >= bounds).any():
        raise ValueError(label + "超出範圍或格式有誤")
    return p


def on_ice(point):
    p = np.asarray(point)
    radius = RINK_CORNER_RADIUS_M
    return bool(np.isfinite(p).all() and np.linalg.norm(p - np.clip(p, radius, np.array(SIZE)-radius)) <= radius + 1e-9)


class GeometryMeasurement(DefenseMeasurement):
    def suggest(self):
        # This mode has neither a player silhouette nor a validated motion path.
        return {"status": "unavailable", "reason": "只比較指定落點"}


def pace(start, end, fps, distance_m, positions, confirmed, earliest=None):
    unknown = {"status": "unknown"}
    if not confirmed or end is None:
        return {**unknown, "reason": "需確認出手幀、連續身分與逐幀校正"}
    if type(end) is not int or end <= start or not isfinite(fps) or fps <= 0:
        raise ValueError("出手幀須晚於起始幀，影片幀率須有效")
    if earliest is not None and (type(earliest) is not int or not start<earliest<=end):
        raise ValueError("最早出手幀須在起始幀之後，且不得晚於最後可能出手幀")
    steps = []
    for i in range(start, end):
        if positions.get(i) is None or positions.get(i+1) is None:
            return {**unknown, "reason": f"第 {i}–{i+1} 幀 D1 軌跡中斷或缺少冰面座標"}
        step = dist(positions[i], positions[i+1])
        if not isfinite(step) or step * fps > 15:
            return {**unknown, "reason": f"第 {i}–{i+1} 幀軌跡跳點，請複核 ID 與校正"}
        steps.append(step)
    seconds = (end-start) / fps
    if earliest is not None and earliest < end:
        short = (earliest-start)/fps
        return {"status":"interval","start_frame":start,"release_range":[earliest,end],
                "seconds_range":[short,seconds],
                "minimum_average_mps_range":[distance_m/seconds,distance_m/short],
                "observed_average_mps_at_bounds":[sum(steps[:earliest-start])/short,sum(steps)/seconds],
                "basis":"uncertain_release_straight_line_lower_bound"}
    return {"status": "estimate", "start_frame": start, "release_frame": end,
            "seconds": seconds, "minimum_average_mps": distance_m/seconds,
            "observed_distance_m": sum(steps), "observed_average_mps": sum(steps)/seconds,
            "basis": "straight_line_lower_bound_vs_observed_box_feet_not_feasibility"}


class Analysis:
    def __init__(self, directory, video=None):
        self.directory = directory
        summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
        self.video = Path(video or summary.get("source_absolute") or ROOT / summary["source"])
        if not self.video.is_file():
            raise ValueError("找不到原影片，請以 --video 指定相同來源")
        self.fps = float(summary["source_fps"])
        if not isfinite(self.fps) or self.fps <= 0:
            raise ValueError("無效的影片幀率")
        self.frames = {}
        self.positions = {}
        self.studio = None
        self.drafts = None
        self.draft_example = None
        digest = sha256()
        for filename in ("geometry.jsonl", "tracks.csv", "frames.csv", "summary.json"):
            digest.update((directory / filename).read_bytes())
        self.run_id = digest.hexdigest()
        with (directory / "geometry.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                self.frames[row["frame"]] = {**row, "tracks": []}
        self.start = summary["start_frame"]
        self.end = self.start + summary["frames"] - 1
        if list(self.frames) != list(range(self.start, self.end+1)) or not self.frames:
            raise ValueError("影格清單不連續")
        with (directory / "frames.csv").open(encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                self.frames[int(row["frame"])]["inliers"] = int(row["calibration_inliers"])
        with (directory / "tracks.csv").open(encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                frame, track = int(row["frame"]), int(row["track_id"])
                box = [float(row[k+"_px"]) for k in ("x1","y1","x2","y2")]
                w,h = self.frames[frame]["size"]
                self.frames[frame]["tracks"].append({
                    "id": track, "team": int(row["team"]), "box": box,
                    "foot": [min((box[0]+box[2])/2, w-1), min(box[3], h-1)]})
                if row["x_m"] and row["y_m"] and self.frames[frame]["image_to_ice"] is not None:
                    xy = [float(row["x_m"]), float(row["y_m"])]
                    if on_ice(xy):
                        self.positions.setdefault(track, {})[frame] = xy

    @lru_cache(maxsize=3)
    def image(self, index):
        if index not in self.frames:
            raise ValueError("幀號超出分析範圍")
        frame = rink_frame(self.video, index)
        if sha256(frame.tobytes()).hexdigest() != self.frames[index]["frame_sha256"]:
            raise ValueError("解碼內容與分析時不同，請檢查來源影片或重跑分析")
        return frame

    def info(self):
        examples = []
        for file in ("clip_example.json", "clip_example_827.json"):
            example = json.loads((ROOT / file).read_text(encoding="utf-8"))
            item = self.frames.get(example["frame"])
            if item and example["frame_sha256"] == item["frame_sha256"] and any(
                    actor["id"] == example["track_id"] and actor["box"] == example["detector_box"]
                    for actor in item["tracks"]):
                examples.append(example)
        if self.studio:
            examples.extend(self.studio.profiles.values())
        if self.draft_example:
            sample=self.draft_example
            examples.append({**sample["request"],"draft_edits":sample["edits"]})
        return dict(video=self.video.name, run_id=self.run_id, fps=self.fps, start=self.start, end=self.end,
                    rink_size=SIZE, frames=list(self.frames.values()), examples=examples,
                    drafts=self.drafts is not None, draft_generation=self.studio is not None)

    @lru_cache(maxsize=128)
    def hint(self,index):
        draft = puck_suggestion(self.frames,index,self.fps,SIZE)
        return inspect_puck(self.image(index),draft) if draft else None

    def propagate(self, body):
        i,j = body["frame"],body["to"]
        if body.get("run_id")!=self.run_id or body.get("confirmed") is not True:
            raise ValueError("請先確認來源影格和校正")
        if type(i) is not int or type(j) is not int or not 1<=abs(j-i)<=5:
            raise ValueError("請選擇前後五幀內的另一幀")
        mapped = self._transfer(i,j,encode(body["matrix"]),encode(body.get("posts")))
        return {**mapped, "source":i, "frame":j, "source_sha256":self.frames[i]["frame_sha256"]}

    @lru_cache(maxsize=32)
    def _transfer(self,i,j,matrix,posts):
        return transfer(self.image(i),self.image(j),self.frames[i],self.frames[j],
                        json.loads(matrix),json.loads(posts))

    def release_preview(self, frame, track, end):
        if not all(type(v) is int for v in (frame,track,end)) or not self.start<=frame<end<=self.end:
            raise ValueError("請選擇關鍵幀之後的出手時間")
        if not any(t["id"]==track for t in self.frames[frame]["tracks"]):
            raise ValueError("D1 不在起始幀")
        rows = []
        for i in range(max(self.start,end-2),min(self.end,end+2)+1):
            item = self.frames[i]
            rows.append({"frame":i,"sha256":item["frame_sha256"],"puck":item["puck_px"],
                         "d1":next((t["box"] for t in item["tracks"] if t["id"]==track),None)})
        return {"frames":rows,"fps":self.fps,"seconds":(end-frame)/self.fps}

    def evaluate(self, request):
        if not isinstance(request, dict) or request.get("run_id") != self.run_id:
            raise ValueError("分析版本不符，請重新載入")
        frame, track = request.get("frame"), request.get("track_id")
        if type(frame) is not int or frame not in self.frames or type(track) is not int:
            raise ValueError("請指定有效影格與 D1")
        item = self.frames[frame]
        self.image(frame)
        d1 = next((p for p in item["tracks"] if p["id"] == track), None)
        if not d1:
            raise ValueError("此幀沒有選定的 D1")
        values = request.get("matrix", item["image_to_ice"])
        if values is None:
            raise ValueError("缺少校正，需人工補上 H")
        if request.get("confirmed") is not True:
            raise ValueError("請確認 D1 與冰場校正")
        H = np.asarray(values, dtype=float)
        if H.shape != (3,3) or not np.isfinite(H).all() or np.linalg.matrix_rank(H) < 3:
            raise ValueError("需要有效的 3 × 3 校正矩陣")
        inverse = np.linalg.inv(H)
        size = item["size"]
        foot = pair(request.get("foot", d1["foot"]), size, "冰刀")
        source = project(H, foot)
        if not on_ice(source):
            raise ValueError("原位投影在冰場外，請檢查冰刀與校正")
        polygons = request.get("protected", [])
        if not isinstance(polygons, list):
            raise ValueError("保護區格式錯誤")
        masks = []
        for poly in polygons:
            if not isinstance(poly, list) or len(poly) < 3:
                raise ValueError("保護區至少需要三點")
            masks.append(np.array([pair(p,size,"保護區") for p in poly], np.float32))
        tracks = []
        for other in item["tracks"]:
            if other["id"] == track:
                continue
            try:
                xy = project(H, other["foot"])
            except ValueError:
                continue
            if on_ice(xy):
                tracks.append(dict(position=xy.tolist(),team=other["team"],track_id=other["id"]))
        puck = request.get("puck")
        posts = request.get("posts")
        if puck is not None:
            pair(puck, size, "冰球")
        if posts is not None:
            if not isinstance(posts, list) or len(posts) != 2:
                raise ValueError("請提供兩根門柱")
            for pt in posts:
                pair(pt, size, "門柱")
        case = {"video": self.video.name, "track_id": track, "frame": frame, "shot_lane": {
            "goal_side": request.get("side"), "puck_px": puck, "goal_posts_px": posts,
            "blocking_radius_m": .45, "calibration_reviewed": request.get("shot_confirmed") is True}}
        player = SimpleNamespace(source_m=source, image_to_ice=H, repair=SimpleNamespace(shape=size[::-1]))
        defense = GeometryMeasurement(case, player, SIZE, tracks)
        end = request.get("release")
        earliest = request.get("release_from")
        if end is not None and (type(end) is not int or not frame < end <= self.end):
            raise ValueError("出手幀必須在起始幀之後及片段範圍內")
        if earliest is not None and (type(earliest) is not int or end is None or not frame<earliest<=end):
            raise ValueError("請檢查出手區間，或清除最早幀以使用單一時間")
        if earliest is not None and request.get("time_confirmed") is True:
            self.image(earliest)
        if end is not None and request.get("time_confirmed") is True:
            self.image(end)
        positions = self.positions.get(track, {})
        targets = request.get("targets")
        if not isinstance(targets, list) or not 1 <= len(targets) <= 2:
            raise ValueError("請提供一至兩個站位")
        plans = []
        for target in targets:
            xy = pair(target, SIZE, "站位")
            if not on_ice(xy):
                raise ValueError("站位超出圓角冰場")
            px = pair(project(inverse, xy), size, "站位投影")
            if any(cv2.pointPolygonTest(poly, tuple(px), False) >= 0 for poly in masks):
                raise ValueError("站位接點落在保護區")
            distance = float(np.linalg.norm(xy-source))
            timing = pace(frame, end, self.fps, distance, positions, request.get("time_confirmed") is True, earliest)
            plans.append({"label": "D1", "source_frame": frame, "track_id": track, "source_m": source.tolist(),
                          "target_m": xy.tolist(), "target_px": px.tolist(), "distance_m": distance,
                          "defense": defense.measure(xy), "timing": timing,
                          "animation": animation_info(SIZE, source, xy)})
        evidence = {"foot": "detector_box" if foot.tolist() == d1["foot"] else "manual",
                    "calibration": "automatic" if values == item["image_to_ice"] else "manual",
                    "puck": "missing" if puck is None else "detector" if puck == item["puck_px"] else "manual",
                    "posts": "manual" if posts else "missing", "protected_count": len(masks)}
        if request.get("use_hint"):
            hint = self.hint(frame)
            if not hint or puck != hint["point"]:
                raise ValueError("冰球候選已變更，請重選")
            evidence.update(puck="gap_candidate", puck_hint=hint)
        if request.get("transfer") is not None:
            ref = request["transfer"]
            if not isinstance(ref,dict) or ref.get("to")!=frame:
                raise ValueError("校正來源不符")
            mapped = self.propagate(ref)
            if not np.allclose(mapped["matrix"],H,rtol=1e-7,atol=1e-8):
                raise ValueError("鄰幀校正已變更，請重新核對")
            evidence.update(calibration="optical_flow",transfer=mapped)
        if end is not None and self.frames.get(end) and request.get("time_confirmed") is True:
            evidence["release_window"] = self.release_preview(frame,track,end)
            if earliest is not None and earliest!=end:
                evidence["earliest_window"] = self.release_preview(frame,track,earliest)
        observed = sorted(positions)
        track_frames = [i for i, entry in self.frames.items() if any(t["id"] == track for t in entry["tracks"])]
        span = track_frames[-1] - track_frames[0] + 1
        quality = {"span_frames": span, "detected_frames": len(track_frames),
                   "missing_frames": span - len(track_frames), "projected_frames": len(observed),
                   "id_gaps": sum(b-a > 1 for a,b in zip(track_frames,track_frames[1:])),
                   "valid_segments": sum(b-a == 1 and dist(positions[a],positions[b])*self.fps <= 15
                                         for a,b in zip(observed,observed[1:]))}
        quality["observed_seconds"] = quality["valid_segments"] / self.fps
        return {"mode": "geometry_only", "video": self.video.name, "frame_sha256": item["frame_sha256"],
                "track_quality": quality,
                "fps": self.fps, "request": request, "evidence": evidence, "tracks": tracks,
                "source_px": foot.tolist(), "image_to_ice": H.tolist(), "plans": plans}, defense

    def movie(self, request, index, path):
        result, defense = self.evaluate(request)
        if type(index) is not int or not 0 <= index < len(result["plans"]):
            raise ValueError("找不到指定站位")
        write_animation(path, RINK, SIZE, result["tracks"], result["plans"][index],
                        defense.lane.coverage if defense.lane else None)


def handler(analysis):
    assets = ROOT / "defense_review"
    files = {"/": ("text/html; charset=utf-8", assets/"clip.html"),
             "/clip.js": ("text/javascript; charset=utf-8", assets/"clip.js"),
             "/draft.js": ("text/javascript; charset=utf-8", assets/"draft.js"),
             "/clip.css": ("text/css; charset=utf-8", assets/"clip.css"),
             "/rink.png": ("image/png", RINK)}

    class Handler(BaseHTTPRequestHandler):
        def send_bytes(self, kind, data, code=200):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def do_GET(self):
            path = urlsplit(self.path).path
            try:
                if path in files:
                    kind, file = files[path]
                    self.send_bytes(kind, file.read_bytes())
                elif path == "/info":
                    self.send_bytes("application/json", encode(analysis.info()))
                elif path.startswith("/hint/"):
                    self.send_bytes("application/json",encode(analysis.hint(int(path.split("/")[-1]))))
                elif path.startswith("/frame/"):
                    image = analysis.image(int(path.split("/")[-1]))
                    self.send_bytes("image/png", cv2.imencode(".png", image, [cv2.IMWRITE_PNG_COMPRESSION,1])[1].tobytes())
                else:
                    self.send_error(404)
            except (KeyError, ValueError, OSError, cv2.error) as e:
                self.send_bytes("application/json", encode({"error": str(e)}), 400)

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length", 0))
                if self.headers.get_content_type() != "application/json" or not 0 < n <= 524288:
                    raise ValueError("請求格式錯誤")
                body = json.loads(self.rfile.read(n), parse_constant=lambda x: None)
                if not isinstance(body,dict):
                    raise ValueError("需要 JSON 物件")
                if self.path == "/draft/extract" and analysis.drafts:
                    self.send_bytes("application/json",encode(analysis.drafts.extractor.extract(analysis,body)))
                elif self.path == "/draft/preview" and analysis.drafts:
                    preview,_=analysis.drafts.preview(body)
                    self.send_bytes("image/png",cv2.imencode(".png",preview)[1].tobytes())
                elif self.path == "/draft/job" and analysis.drafts and analysis.studio:
                    key=body["id"] if "id" in body else analysis.drafts.submit(body)
                    self.send_bytes("application/json",encode(analysis.drafts.status(key)))
                elif self.path == "/draft/image" and analysis.drafts and analysis.studio:
                    self.send_bytes("image/png",analysis.drafts.image(body["id"]))
                elif self.path == "/draft/contact" and analysis.drafts and analysis.studio:
                    self.send_bytes("application/json",encode(analysis.drafts.contact(body["id"],body["point"])))
                elif self.path == "/transfer":
                    self.send_bytes("application/json",encode(analysis.propagate(body)))
                elif self.path == "/release":
                    self.send_bytes("application/json",encode(analysis.release_preview(
                        body["frame"],body["track_id"],body["release"])))
                elif self.path == "/studio/preview" and analysis.studio:
                    self.send_bytes("image/png",analysis.studio.preview(body))
                elif self.path == "/studio/job" and analysis.studio:
                    self.send_bytes("application/json",encode(analysis.studio.job(body)))
                elif self.path == "/studio/image" and analysis.studio:
                    self.send_bytes("image/png",analysis.studio.image(body))
                elif self.path == "/evaluate":
                    self.send_bytes("application/json", encode(analysis.evaluate(body)[0]))
                elif self.path == "/animation":
                    with TemporaryDirectory() as folder:
                        path = Path(folder) / "path.mp4"
                        analysis.movie(body["request"], body["index"], path)
                        self.send_bytes("video/mp4", path.read_bytes())
                else:
                    self.send_error(404)
            except (KeyError, ValueError, TypeError, OSError, cv2.error, OverflowError, np.linalg.LinAlgError) as e:
                self.send_bytes("application/json", encode({"error": str(e)}), 400)
            except (RuntimeError, ImportError, AttributeError, IndexError) as e:
                self.send_bytes("application/json", encode({"error": str(e)}), 500)
    return Handler


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("analysis", type=Path)
    parser.add_argument("--video", type=Path)
    parser.add_argument("--port", type=int, default=8780)
    parser.add_argument("--studio", action="store_true", help="Enable local preview/redraw for exact annotated profiles")
    parser.add_argument("--drafts", action="store_true", help="Enable D1 mask and pose extraction")
    parser.add_argument("--draft-device",default="cpu",help="cpu or CUDA index")
    parser.add_argument("--draft-example",type=Path,help="Optional checked experiment file for this analysis")
    parser.add_argument("--comfy-port", type=int, default=8191)
    args = parser.parse_args()
    try:
        dataset = Analysis(args.analysis, args.video)
        if args.drafts:
            from draft_render import DraftService
            dataset.drafts=DraftService(dataset,args.draft_device,args.comfy_port)
            if args.draft_example:
                sample=json.loads(args.draft_example.read_text(encoding="utf-8"))
                dataset.evaluate({**sample["request"],"confirmed":True})
                sample["edits"]["checked"]=False
                sample["request"]["confirmed"]=False
                dataset.draft_example=sample
        if args.studio:
            from clip_studio import Studio
            dataset.studio = Studio(dataset, args.comfy_port)
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler(dataset)) as server:
            print(f"http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()
    except (ValueError, OSError, KeyError) as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        pass
