"""Offline archive integrity checks and an explicitly synthetic browser-test server."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import Lock
from http.server import ThreadingHTTPServer

import numpy as np

from defense_review import Review, handler
from human_review import ReviewConflict
from refine_player import read_image
from review_archive import ReviewArchive
from what_if import ROOT, filesystem_path, write_png


CASES = {150: ("what_if_case.json", "whatif-defense-step1"),
         592: ("what_if_shot_case.json", "whatif-defense-step3-guided")}


def make_review(frame, storage):
    case, repair = CASES[frame]
    review = Review(json.loads((ROOT / case).read_text(encoding="utf-8")), ROOT / "output-videos" / repair, 1)
    review.enable_redraw()
    review.enable_archive(storage=storage, origin="automated_ui_test")
    return review


def verify():
    rows = []
    with TemporaryDirectory(dir=filesystem_path(ROOT / "all-runs"), prefix="archive-integrity-") as temporary:
        temporary = Path(temporary)
        for frame in CASES:
            review = make_review(frame, temporary / "test-reviews")
            try:
                catalog = review.archive.catalog()
                assert len(catalog["results"]) == 2 and all(item["available"] for item in catalog["results"])
                for item in catalog["results"]:
                    snapshot = review.archive.snapshot(item["id"])
                    report = snapshot["report"]
                    assert report["human_review"]["decision"] == "pending"
                    payload = {"id": item["id"], "binding_hash": snapshot["binding_hash"], "revision": 0,
                               "point": report["expected_contact_px"], "plausible": True, "repair_quality": "pass",
                               "confirmed": True, "decision": "accept", "notes": "自動化合成標點，不列入人工驗收"}
                    accepted = review.archive.update(payload)
                    assert accepted["report"]["human_review"]["origin"] == "automated_ui_test"
                    assert review.archive.catalog()["user_accepted_count"] == 0
                    try:
                        review.archive.update(payload)
                        raise AssertionError("Stale revision was accepted")
                    except ReviewConflict:
                        pass
                    payload.update(revision=1, decision="reject", failure_reasons=["source_repair"], notes="合成測試：原位修補")
                    rejected = review.archive.update(payload)
                    reopened = ReviewArchive(review, storage=temporary / "test-reviews", origin="automated_ui_test")
                    assert reopened.snapshot(item["id"])["report"]["human_review"] == rejected["report"]["human_review"]
                    rows.append({"id": item["id"], "source_frame": frame, "target_m": report["target_m"],
                                 "seed": report["seed"], "image_sha256": report["image_sha256"],
                                 "offline_load": True, "synthetic_not_human": True, "restart_persistence": True})
                if frame == 150:
                    # Mutate copies only. The four real source artifacts and reviews are read-only.
                    entry = deepcopy(next(iter(review.archive.entries.values())))
                    saved_path = filesystem_path(ROOT / entry["report"])
                    saved = json.loads(saved_path.read_text(encoding="utf-8"))
                    source_attempt = review.archive.cache / saved["cache_key"] / saved["job_id"]
                    clone_cache = temporary / "cache"
                    clone_attempt = clone_cache / saved["cache_key"] / saved["job_id"]
                    shutil.copytree(source_attempt, clone_attempt)
                    exported = temporary / "exported"
                    exported.mkdir()
                    for name in ("report.json", "what-if.png"):
                        (exported / name).write_bytes((saved_path.parent / name).read_bytes())
                    entry["report"] = str(exported / "report.json")
                    spec = temporary / "spec.json"
                    spec.write_text(json.dumps({"schema_version": 1, "results": [entry]}), encoding="utf-8")
                    clone = ReviewArchive(review, spec=spec, cache=clone_cache, storage=temporary / "mutated-reviews", origin="automated_ui_test")
                    old = clone.snapshot(entry["id"])
                    image = read_image(exported / "what-if.png")
                    pack = next(clone_attempt.glob("*/redraw-mask-full.png")).parent
                    yy, xx = np.nonzero(read_image(pack / "redraw-mask-full.png", mask=True))
                    image[yy[len(yy)//2], xx[len(xx)//2], 0] ^= 1
                    write_png(exported / "what-if.png", image)
                    write_png(clone_attempt / "result/redrawn.png", image)
                    changed = clone.snapshot(entry["id"])
                    assert changed["binding_hash"] != old["binding_hash"]
                    assert changed["report"]["human_review"]["revision"] == 0
                    try:
                        clone.update({"id": entry["id"], "binding_hash": old["binding_hash"]})
                        raise AssertionError("Changed image accepted old binding")
                    except ReviewConflict:
                        pass
                    tampered = deepcopy(saved)
                    tampered["target_m"][0] += .5
                    (exported / "report.json").write_text(json.dumps(tampered), encoding="utf-8")
                    assert clone.catalog()["results"][0]["available"] is False
            finally:
                review.worker.shutdown()
    return {"results": rows, "changed_image_invalidates_review": True, "wrong_target_rejected": True,
            "revision_conflicts_rejected": True, "all_passed": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    check = sub.add_parser("verify")
    check.add_argument("--output", type=Path, default=ROOT / "output-videos/whatif-defense-step5-4-7/integrity.json")
    serve = sub.add_parser("serve-test")
    serve.add_argument("--frame", type=int, choices=CASES, required=True)
    serve.add_argument("--port", type=int, required=True)
    serve.add_argument("--storage", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "verify":
        result = verify()
        output = filesystem_path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result))
    else:
        review = make_review(args.frame, args.storage)
        try:
            with ThreadingHTTPServer(("127.0.0.1", args.port), handler(review)) as server:
                server.prepare_lock = Lock()
                print(f"Synthetic review test only: http://127.0.0.1:{args.port}", flush=True)
                server.serve_forever()
        finally:
            review.worker.shutdown()


if __name__ == "__main__":
    main()
