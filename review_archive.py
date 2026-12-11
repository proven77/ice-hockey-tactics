"""Inspect archived results without generating, rounding targets, or changing historical reports."""
from copy import deepcopy
from hashlib import sha256
import json
import re

import cv2
import numpy as np

from human_review import HumanReviewStore, ReviewConflict, CRITERIA_VERSION, user_accepted
from refine_player import read_image
from review_redraw import fingerprint
from what_if import ROOT, filesystem_path, composite, placement_report


class ReviewArchive:
    def __init__(self, review, spec=None, storage=None, cache=None, origin="user_manual_review"):
        self.review = review
        self.cache = filesystem_path(cache or ROOT / "output-videos/defense-review-redraw")
        data = json.loads(filesystem_path(spec or ROOT / "review_archive_cases.json").read_text(encoding="utf-8"))
        if data["schema_version"] != 1:
            raise ValueError("不支援的歷史結果清單版本")
        self.entries = {}
        for entry in data["results"]:
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", entry["id"]) or entry["id"] in self.entries:
                raise ValueError("歷史結果 ID 不合法或重複")
            if entry["frame"] == review.case["frame"]:
                self.entries[entry["id"]] = entry
        self.store = HumanReviewStore(storage or ROOT / "output-videos/defense-review-human", origin)

    def load(self, entry_id):
        if entry_id not in self.entries:
            raise ValueError("此關鍵幀沒有指定的歷史結果")
        entry = self.entries[entry_id]
        path = filesystem_path(ROOT / entry["report"])
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved.get("result_kind") != "pose_redraw" or any(saved[k] != self.review.case[c] for k, c in (
            ("source_frame", "frame"), ("source_video", "video"), ("track_id", "track_id"))):
            raise ValueError("歷史結果與目前來源幀或球員不符")
        if not re.fullmatch(r"[a-f0-9]{64}", saved["cache_key"]) or not re.fullmatch(r"[a-f0-9]{32}", saved["job_id"]):
            raise ValueError("歷史快取識別不合法")
        key_root = self.cache / saved["cache_key"]
        attempt = key_root / saved["job_id"]
        packs = [p.parent for p in attempt.glob("*/redraw-mask-full.png")]
        if len(packs) != 1:
            raise ValueError("歷史結果缺少唯一的原始輸入包")
        pack = packs[0]
        result = attempt / "result"
        if not result.is_dir():
            ready = json.loads((key_root / "ready.json").read_text(encoding="utf-8"))
            if not re.fullmatch(r"[a-f0-9]{32}", ready["attempt"]):
                raise ValueError("歷史結果來源識別不合法")
            result = key_root / ready["attempt"] / "result"
        raw, checks = self.review.redraw.validate_result(result, pack)
        source = json.loads((pack / "report.json").read_text(encoding="utf-8"))
        player = self.review.player
        placement, tactics = self.review.describe_placement(saved["target_m"])
        if source["target_m"] != saved["target_m"] or raw["identity"] != saved["identity"]:
            raise ValueError("歷史圖的完整落點或生成身分不符")
        if not np.array_equal(read_image(pack / "original.png"), self.review.frame):
            raise ValueError("歷史原圖與目前來源影格不符")
        if not np.array_equal(source["image_to_ice"], player.image_to_ice) or not np.array_equal(
                read_image(pack / "original-repair-mask.png", mask=True), player.repair) or not np.array_equal(
                read_image(pack / "protected-mask-full.png", mask=True), player.protected.astype(np.uint8) * 255):
            raise ValueError("歷史結果的校正或保護遮罩已不相符")
        image_path = path.parent / "what-if.png"
        content = image_path.read_bytes()
        raw_content = (result / "redrawn.png").read_bytes()
        if content != raw_content:
            raise ValueError("歷史成圖與原始生成檔案不符，請核對來源")
        preview = read_image(pack / "opencv.png")
        background = read_image(pack / "repaired-background.png")
        if not np.array_equal(preview, composite(background, player, placement)):
            raise ValueError("歷史預覽與目前落點合成不符")
        _, preview_report = placement_report(self.review.frame, preview, player, placement)
        preview_report.update(tactics, result_kind="opencv_preview", expected_contact_px=placement.applied_foot_px.tolist(),
                              position_review={"status": "deterministic_placement"})
        if not np.allclose(saved["expected_contact_px"], placement.applied_foot_px, rtol=0, atol=1e-8):
            raise ValueError("歷史圖的指定接點與校正不符")
        image_sha = sha256(content).hexdigest()
        binding = fingerprint({"id": entry_id, "image_sha256": image_sha, "input": raw["identity"],
                               "source_version": saved["source_version"], "target_m": saved["target_m"],
                               "case": self.review.case, "criteria": CRITERIA_VERSION})
        manual = self.store.read(binding)
        report = deepcopy(saved)
        report.update(archive_id=entry_id, binding_hash=binding, image_sha256=image_sha,
                      verification=checks, human_review=manual, delivery="archived_result", active_review="human_review")
        report["user_accepted"] = user_accepted(manual)
        for field in ("ui_display_seconds", "ui_result_ready_seconds"):
            if field in report:
                report["historical_" + field] = report.pop(field)
        # Assistant/test estimates are historical evidence, never a user's acceptance.
        report["historical_position_review"] = deepcopy(saved.get("position_review"))
        report["position_review"] = {"status": "needs_review", "contact_measurement": manual["contact_measurement"],
                                     "reviewer": manual["origin"], "person_and_contact_plausible": manual["person_and_contact_plausible"]}
        if user_accepted(manual):
            report["position_review"]["status"] = "usable_for_position_demo"
        x, y, w, h = cv2.boundingRect(player.repair)
        repair_rect = [max(0, x - 16), max(0, y - 16), min(self.review.frame.shape[1], x + w + 16),
                       min(self.review.frame.shape[0], y + h + 16)]
        return {"entry": entry, "report": report, "preview_report": preview_report, "repair_rect": repair_rect,
                "image_bytes": content, "preview": preview, "binding_hash": binding,
                "review_test_mode": self.store.origin == "automated_ui_test"}

    def snapshot(self, entry_id, expected_binding=None):
        loaded = self.load(entry_id)
        if expected_binding is not None and loaded["binding_hash"] != expected_binding:
            raise ReviewConflict("圖片或來源已變更，請重新載入後再驗收")
        return {k: v for k, v in loaded.items() if k not in ("image_bytes", "preview")}

    def catalog(self):
        entries = []
        for entry in self.entries.values():
            item = {"id": entry["id"], "label": entry["label"], "frame": entry["frame"]}
            try:
                loaded = self.snapshot(entry["id"])
                report = loaded["report"]
                item.update(available=True, target_m=report["target_m"], seed=report["seed"],
                            image_sha256=report["image_sha256"], human_review=report["human_review"],
                            user_accepted=user_accepted(report["human_review"]))
            except (OSError, KeyError, TypeError, ValueError, cv2.error) as exc:
                item.update(available=False, error=str(exc), user_accepted=False)
            entries.append(item)
        return {"results": entries, "review_test_mode": self.store.origin == "automated_ui_test",
                "user_accepted_count": sum(item["user_accepted"] for item in entries)}

    def update(self, payload):
        loaded = self.load(payload["id"])
        if payload.get("binding_hash") != loaded["binding_hash"]:
            raise ReviewConflict("圖片或來源已變更，舊紀錄不能套用")
        report = loaded["report"]
        self.store.update(loaded["binding_hash"], payload, expected=report["expected_contact_px"],
                          matrix=self.review.player.image_to_ice, image_size=self.review.frame.shape[1::-1],
                          image_sha256=report["image_sha256"], checks=report["verification"])
        return self.snapshot(payload["id"], loaded["binding_hash"])
