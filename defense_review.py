import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from time import perf_counter
from urllib.parse import urlsplit, parse_qs

import cv2
import numpy as np
import requests

from shot_lane import DefenseMeasurement
from human_review import measure_contact
from tactical_animation import write_animation
from what_if import (RINK, RINK_CORNER_RADIUS_M, ROOT, PlacementError, TacticalViewConverter, case_tracks, check_comfy_ready, composite, comfy_repair,
                     place_player, placement_report, prepare_player, project, repair_reference, repair_workflow,
                     rink_frame, tactical_report)


def blade_case(case):
    """Experimental, per-source visible blade midpoint. Never alter an archived case."""
    for filename, point in (("what_if_case.json", [940.1, 544.5]), ("what_if_shot_case.json", [1049.5, 456.1])):
        if case == json.loads((ROOT / filename).read_text(encoding="utf-8")):
            return {**case, "source_foot_px": point, "anchor_version": "blade-v2-estimate"}
    raise ValueError("此來源沒有第二版冰刀標點")


def compare_contact(report, player, lane):
    """Compare a visible contact to the requested target without substituting it."""
    manual = report.get("human_review", report.get("position_review", {}))
    contact = manual.get("contact_measurement")
    comparison = {"status": "unmarked", "prefer_preview": manual.get("decision") == "reject"}
    if not contact:
        return comparison
    point = np.asarray(contact["frame_px"])
    H = player.image_to_ice
    check = measure_contact(point, report["expected_contact_px"], H, player.repair.shape[::-1])
    comparison.update(status=check["status"], contact_m=project(H, point).tolist(),
                      origin=manual.get("origin", manual.get("reviewer", "unknown")))
    if check["status"] != "estimated_within_threshold":
        comparison["prefer_preview"] = True
    if lane is not None:
        planned = lane.coverage(report["target_m"])
        observed = lane.coverage(comparison["contact_m"])
        perturbed = [lane.coverage(project(H, point + 2*np.array([np.cos(t), np.sin(t)])))
                     for t in np.linspace(0, 2*np.pi, 32, endpoint=False)]
        values = [v["blocked_pct"] for v in perturbed]
        flip = planned["central_blocked"] != observed["central_blocked"]
        comparison.update(planned_pct=planned["blocked_pct"], marked_pct=observed["blocked_pct"],
                          difference_pp=observed["blocked_pct"] - planned["blocked_pct"],
                          central_changed=flip, marked_central_blocked=observed["central_blocked"],
                          sample_range_pct=[min(values), max(values)], annotation_radius_px=2,
                          central_sensitive=any(v["central_blocked"] != observed["central_blocked"] for v in perturbed))
        comparison["prefer_preview"] |= flip or comparison["central_sensitive"]
    return comparison


def png(image):
    ok, encoded = cv2.imencode(".png", image, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    if not ok:
        raise OSError("無法編碼 PNG")
    return encoded.tobytes()


class Review:
    def __init__(self, case, repair_run, comfy_port):
        self.case = case
        self.comfy_url = f"http://127.0.0.1:{comfy_port}"
        source = ROOT / case["video"]
        self.frame = rink_frame(source, case["frame"])
        self.reference = rink_frame(source, case["frame"] - 1)
        self.player = prepare_player(self.frame, case)
        self.rink_size = TacticalViewConverter(RINK).size_m
        self.background = self.cached_background(repair_run) if repair_run else None
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.pending = None
        self.tracks = case_tracks(case, self.player.image_to_ice)
        self.defense = DefenseMeasurement(case, self.player, self.rink_size, self.tracks)
        self.metadata = {
            "frame": case["frame"], "reference_frame": case["frame"] - 1, "rink_size": self.rink_size,
            "image_size": self.frame.shape[1::-1], "source_m": self.player.source_m.tolist(),
            "source_px": self.player.source_px.tolist(), "ice_to_image": self.player.ice_to_image.tolist(),
            "tracks": self.tracks, "defense": self.defense.measure(self.player.source_m),
            "rink_corner_radius_m": RINK_CORNER_RADIUS_M,
        }
        self.redraw = None
        self.archive = None

    def enable_redraw(self, cache_root=None, legacy_root=None):
        from review_redraw import RedrawQueue
        self.redraw = RedrawQueue(self, cache_root, legacy_root)
        if self.case.get("anchor_version") == "blade-v2-estimate":
            spec = json.loads((ROOT / "player_redraw_cases.json").read_text(encoding="utf-8"))
            for fixture in spec["fixtures"].values():
                original = json.loads((ROOT / fixture["case"]).read_text(encoding="utf-8"))
                if self.case == blade_case(original):
                    # Reuse source joints, never a legacy result or preset with a different anchor.
                    self.redraw.fixture = fixture
                    self.redraw.preset = {"target_m": None}
                    self.redraw.metadata.update(supported=True, preset=None)
                    self.metadata["anchor_version"] = self.case["anchor_version"]
                    break
        self.metadata["redraw"] = self.redraw.metadata

    def enable_archive(self, spec=None, storage=None, origin="user_manual_review"):
        from review_archive import ReviewArchive
        self.archive = ReviewArchive(self, spec=spec, storage=storage, origin=origin)

    def cached_background(self, path):
        report = json.loads((path / "report.json").read_text(encoding="utf-8"))
        graph = json.loads((path / "comfy-workflow-api.json").read_text(encoding="utf-8"))
        expected = repair_workflow(graph["4"]["inputs"]["image"], graph["5"]["inputs"]["image"],
                                   graph["13"]["inputs"]["filename_prefix"], 103)
        if (report["source_video"], report["source_frame"], report["track_id"], report["seed"]) != (
            self.case["video"], self.case["frame"], self.case["track_id"], 103
        ) or graph != expected or report.get("repair_reference") != self.case.get("repair_reference"):
            raise ValueError("修補快取的案例、seed、參考幀或工作流不符")
        # Ultralytics replaces cv2.imread and turns grayscale masks into H x W x 1.
        from refine_player import read_image
        original = read_image(path / "original.png")
        mask = read_image(path / "repair-mask.png", mask=True)
        background = read_image(path / "repaired-background.png")
        if not np.array_equal(original, self.frame) or not np.array_equal(mask, self.player.repair):
            raise ValueError("修補快取的原圖或遮罩不符")
        if background is None or background.shape != self.frame.shape:
            raise ValueError("修補快取缺少背景或尺寸不符")
        if np.any(background[mask == 0] != self.frame[mask == 0]):
            raise ValueError("修補快取在遮罩外有變更")
        return background, report["comfy_prompt_id"]

    def repair(self):
        cache_root = ROOT / "all-runs"
        cache_root.mkdir(exist_ok=True)
        output = Path(mkdtemp(prefix="defense-review-", dir=cache_root))
        with requests.Session() as session:
            session.trust_env = False
            check_comfy_ready(session, self.comfy_url)
            reference = repair_reference(self.case, self.frame)
            return comfy_repair(self.frame, self.player.repair, session, self.comfy_url, output, 103, reference)

    def describe_placement(self, target):
        placement = place_player(self.player, target, self.rink_size)
        return placement, tactical_report(self.case, self.rink_size, self.player, placement, self.defense)


def handler(review):
    web = ROOT / "defense_review"
    assets = {"/": ("text/html; charset=utf-8", (web / "index.html").read_bytes()),
              "/review.css": ("text/css; charset=utf-8", (web / "review.css").read_bytes()),
              "/review.js": ("text/javascript; charset=utf-8", (web / "review.js").read_bytes()),
              "/rink.png": ("image/png", RINK.read_bytes()),
              "/original.png": ("image/png", png(review.frame)),
              "/reference.png": ("image/png", png(review.reference)),
              "/case": ("application/json", json.dumps(review.metadata).encode())}

    class Handler(BaseHTTPRequestHandler):
        def send_result(self, status, snapshot):
            report = snapshot.get("report")
            if report and report.get("result_kind") == "pose_redraw":
                report["contact_comparison"] = compare_contact(report, review.player, review.defense.lane)
                if "anchor_version" in review.case:
                    report["anchor_version"] = review.case["anchor_version"]
            self.send_json(status, snapshot)

        def send_data(self, status, content_type, data, report=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if report is not None:
                self.send_header("X-Placement", json.dumps(report, separators=(",", ":")))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def send_json(self, status, value):
            self.send_data(status, "application/json", json.dumps(value).encode())

        def do_GET(self):
            path = urlsplit(self.path)
            if path.path.startswith("/archive") and review.archive:
                from human_review import ReviewConflict
                try:
                    if path.path == "/archive":
                        self.send_json(200, review.archive.catalog())
                        return
                    query = parse_qs(path.query)
                    entry_id = query["id"][0]
                    if path.path == "/archive/result":
                        self.send_result(200, review.archive.snapshot(entry_id))
                    elif path.path in ("/archive/image", "/archive/preview"):
                        loaded = review.archive.load(entry_id)
                        if loaded["binding_hash"] != query["binding"][0]:
                            raise ReviewConflict("圖片或來源已變更，請重新載入")
                        content = loaded["image_bytes"] if path.path == "/archive/image" else png(loaded["preview"])
                        self.send_data(200, "image/png", content)
                    else:
                        self.send_error(404)
                except ReviewConflict as exc:
                    self.send_json(409, {"error": str(exc)})
                except (KeyError, ValueError, TypeError, OSError, cv2.error) as exc:
                    self.send_json(400, {"error": str(exc)})
                return
            if path.path in ("/redraw/status", "/redraw/image") and review.redraw:
                try:
                    job_id = parse_qs(path.query)["id"][0]
                    if path.path == "/redraw/status":
                        self.send_result(200, review.redraw.get(job_id))
                    else:
                        self.send_data(200, "image/png", review.redraw.image(job_id))
                except (KeyError, ValueError) as exc:
                    self.send_json(400, {"error": str(exc)})
                return
            asset = assets.get(self.path)
            if asset:
                self.send_data(200, *asset)
            else:
                self.send_error(404)

        def do_POST(self):
            if self.headers.get_content_type() != "application/json":
                self.send_json(415, {"error": "需要 JSON 請求"})
                return
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 16384:
                    raise ValueError("請求大小不符")
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError("需要 JSON 物件")
                if self.path == "/prepare":
                    self.prepare(payload.get("retry") is True)
                elif self.path == "/measure":
                    placement = place_player(review.player, payload["target"], review.rink_size)
                    self.send_json(200, review.defense.measure(placement.target_m))
                elif self.path == "/render":
                    self.render(payload["target"])
                elif self.path == "/animation":
                    self.animation(payload["target"])
                elif self.path == "/redraw":
                    self.send_result(202, review.redraw.submit(payload["target"]))
                elif self.path == "/redraw/contact":
                    self.send_result(200, review.redraw.contact(payload))
                elif self.path == "/redraw/cancel":
                    self.send_json(200, review.redraw.cancel(payload["id"]))
                elif self.path == "/archive/review" and review.archive:
                    from human_review import ReviewConflict
                    try:
                        self.send_result(200, review.archive.update(payload))
                    except ReviewConflict as exc:
                        self.send_json(409, {"error": str(exc)})
                else:
                    self.send_error(404)
            except PlacementError as exc:
                self.send_json(400, {"error": exc.user_message, "invalid_placement": True})
            except (KeyError, TypeError, ValueError) as exc:
                self.send_json(400, {"error": str(exc)})
            except OSError:
                self.send_json(500, {"error": "無法處理影像"})

        def prepare(self, retry):
            with self.server.prepare_lock:
                if review.background is not None:
                    self.send_json(200, {"state": "ready"})
                    return
                if review.pending is None or (retry and review.pending.done()):
                    review.pending = review.worker.submit(review.repair)
                if not review.pending.done():
                    self.send_json(202, {"state": "pending"})
                    return
                try:
                    review.background = review.pending.result()
                except (KeyError, OSError, ValueError, requests.RequestException) as exc:
                    self.send_json(503, {"error": f"修補失敗。{exc}"})
                    return
                self.send_json(200, {"state": "ready"})

        def render(self, target):
            started = perf_counter()
            placement, tactics = review.describe_placement(target)
            prepared = review.background
            if prepared is None:
                self.send_json(409, {"error": "修補背景尚未就緒"})
                return
            background, prompt_id = prepared
            edited = composite(background, review.player, placement)
            _, report = placement_report(review.frame, edited, review.player, placement)
            report.update(tactics, comfy_prompt_id=prompt_id, result_kind="opencv_preview",
                          position_review={"status": "deterministic_placement"},
                          expected_contact_px=report["applied_foot_px"])
            data = png(edited)
            if "anchor_version" in review.case:
                report["anchor_version"] = review.case["anchor_version"]
            report["server_ms"] = round((perf_counter() - started) * 1000, 2)
            self.send_data(200, "image/png", data, report)

        def animation(self, target):
            _, report = review.describe_placement(target)
            lane = review.defense.lane
            with TemporaryDirectory(prefix="hockey-animation-") as temp:
                path = Path(temp) / "tactical-path.mp4"
                write_animation(path, RINK, review.rink_size, review.tracks, report, lane.coverage if lane else None)
                data = path.read_bytes()
                if not data:
                    raise OSError("Empty tactical animation")
            self.send_data(200, "video/mp4", data, report)

    return Handler


def main():
    from threading import Lock

    parser = argparse.ArgumentParser(description="Serve a local defensive What-If review.")
    parser.add_argument("--case", type=Path, default=ROOT / "what_if_case.json")
    parser.add_argument("--repair-run", type=Path, help="Reuse a verified What-If experiment output")
    parser.add_argument("--measure-only", action="store_true", help="Print geometry and exit without generating an image")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--blade-v2", action="store_true", help="Use experimental blade midpoint and separate cache")
    parser.add_argument("--comfy-port", type=int, default=8191)
    parser.add_argument("--redraw-cache", type=Path, help="Persistent exact-target redraw cache")
    parser.add_argument("--redraw-run", type=Path, help="Experiment 5.3 reviewed candidate directory")
    parser.add_argument("--archive-spec", type=Path, help="Existing result catalog for manual review")
    parser.add_argument("--human-review-dir", type=Path, help="Image-bound human review records")
    args = parser.parse_args()
    try:
        case = json.loads(args.case.read_text(encoding="utf-8"))
        if args.blade_v2:
            case = blade_case(case)
        if case["frame"] < 1 or not 1 <= args.comfy_port <= 65535:
            raise ValueError("案例需要前一幀，且 ComfyUI 連接埠必須有效")
        review = Review(case, args.repair_run, args.comfy_port)
        if args.measure_only:
            suggestion = review.defense.metadata.get("suggestion", {})
            target = suggestion.get("target_m", review.player.source_m)
            print(json.dumps(review.defense.measure(target), indent=2))
            return
        review.enable_redraw(args.redraw_cache, args.redraw_run)
        if not args.blade_v2 or args.archive_spec:
            review.enable_archive(args.archive_spec, args.human_review_dir)
            review.metadata["archive_enabled"] = True
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler(review)) as server:
            server.prepare_lock = Lock()
            print(f"http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (KeyError, ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
