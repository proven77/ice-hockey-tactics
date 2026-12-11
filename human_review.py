"""Image-bound manual decisions. Automated contact checks never approve an image."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from threading import RLock
from uuid import uuid4

import numpy as np

from what_if import filesystem_path, project


CRITERIA_VERSION = "position-first-human-v1"
FAILURE_REASONS = {"position_offset", "pose_anomaly", "source_repair", "occlusion", "other"}


class ReviewConflict(ValueError):
    pass


def measure_contact(point, expected, matrix, image_size):
    if point is None:
        return None
    point = np.asarray(point, dtype=float)
    expected = np.asarray(expected, dtype=float)
    if point.shape != (2,) or not np.isfinite(point).all() or np.any(point < 0) or np.any(point >= image_size):
        raise ValueError("接點必須在來源影像內")
    error_px = float(np.linalg.norm(point - expected))
    error_m = float(np.linalg.norm(project(matrix, point) - project(matrix, expected)))
    offsets = 2 * np.array([[np.cos(t), np.sin(t)] for t in np.linspace(0, 2 * np.pi, 32, endpoint=False)])
    upper_m = max(float(np.linalg.norm(project(matrix, point + d) - project(matrix, expected))) for d in offsets)
    within = error_px <= 8 and error_m <= .20
    borderline = within and (error_px + 2 > 8 or upper_m > .20)
    return {"method": "manual_support_skate_click", "frame_px": point.tolist(),
            "annotation_uncertainty_px": 2, "error_px": error_px, "error_m": error_m,
            "pixel_threshold": 8, "metre_threshold": .20,
            "status": "near_threshold" if borderline else "estimated_within_threshold" if within else "outside_threshold"}


class HumanReviewStore:
    def __init__(self, root, origin="user_manual_review"):
        if origin not in ("user_manual_review", "automated_ui_test"):
            raise ValueError("Unknown review origin")
        self.root = filesystem_path(root)
        self.origin = origin
        self.lock = RLock()

    def path(self, binding):
        return self.root / binding / "review.json"

    def read(self, binding):
        with self.lock:
            path = self.path(binding)
            if path.exists():
                record = json.loads(path.read_text(encoding="utf-8"))
                if record["binding_hash"] != binding or record["criteria_version"] != CRITERIA_VERSION:
                    raise ReviewConflict("人工紀錄的圖片或判準不符")
                return record
            return {"binding_hash": binding, "criteria_version": CRITERIA_VERSION, "revision": 0,
                    "decision": "pending", "origin": "none", "reviewer": "", "updated_at": None,
                    "contact_measurement": None, "person_and_contact_plausible": False,
                    "source_repair_quality": "unreviewed", "failure_reasons": [], "notes": "", "history": []}

    def update(self, binding, payload, *, expected, matrix, image_size, image_sha256, checks):
        with self.lock:
            old = self.read(binding)
            if type(payload.get("revision")) is not int or payload["revision"] != old["revision"]:
                raise ReviewConflict("紀錄已更新，請重新載入此結果後再儲存")
            decision = payload.get("decision", "pending")
            if decision not in ("pending", "accept", "reject", "unclear"):
                raise ValueError("不支援的驗收決定")
            plausible = payload.get("plausible") is True
            repair = payload.get("repair_quality", "unreviewed")
            if repair not in ("unreviewed", "pass", "fail", "unclear"):
                raise ValueError("請選擇原位修補檢查結果")
            reasons = payload.get("failure_reasons", [])
            if not isinstance(reasons, list) or any(not isinstance(r, str) or r not in FAILURE_REASONS for r in reasons):
                raise ValueError("不支援的問題分類")
            notes, reviewer = payload.get("notes", ""), payload.get("reviewer", "")
            if not isinstance(notes, str) or len(notes) > 1000 or not isinstance(reviewer, str) or len(reviewer) > 80:
                raise ValueError("備註或審查者文字過長")
            measurement = measure_contact(payload.get("point"), expected, matrix, image_size)
            if decision == "accept":
                if payload.get("confirmed") is not True:
                    raise ValueError("採用前需明確確認已完成核對")
                if not measurement or measurement["status"] != "estimated_within_threshold" or not plausible or repair != "pass":
                    raise ValueError("採用需接點符合門檻且不跨不確定範圍、人物合理、原位修補通過")
                if reasons or any(checks[k] != 0 for k in ("protected_changed_pixels", "outside_target_changed_pixels", "outside_all_edits_changed_pixels")):
                    raise ValueError("存在問題分類或像素保護失敗，不可採用")
            if decision == "reject" and (not reasons or ("other" in reasons and not notes.strip())):
                raise ValueError("不採用需選擇原因；其他原因需填備註")
            stamp = datetime.now(timezone.utc).isoformat()
            record = {"binding_hash": binding, "criteria_version": CRITERIA_VERSION, "revision": old["revision"] + 1,
                      "image_sha256": image_sha256, "decision": decision, "origin": self.origin,
                      "reviewer": reviewer.strip() or ("本機使用者" if self.origin == "user_manual_review" else "自動化介面測試"),
                      "updated_at": stamp, "contact_measurement": measurement,
                      "person_and_contact_plausible": plausible, "source_repair_quality": repair,
                      "failure_reasons": sorted(set(reasons)), "notes": notes.strip(),
                      "history": old["history"] + [{k: v for k, v in old.items() if k != "history"}]}
            path = self.path(binding)
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(".review-" + uuid4().hex + ".json")
            temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temporary.replace(path)
            return deepcopy(record)


def user_accepted(record):
    return record.get("decision") == "accept" and record.get("origin") == "user_manual_review"
