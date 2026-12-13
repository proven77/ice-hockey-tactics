"""Read back browser exports and recompute metrics and MP4 from the selected plan."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np

from clip_review import Analysis


def verify(browser, analyses):
    by_id = {analysis.run_id: analysis for analysis in analyses}
    rows = []
    for path in sorted(browser.glob("*-review.json")):
        item = json.loads(path.read_text(encoding="utf-8"))
        request, index = item["request"], item["active"]
        analysis = by_id[request["run_id"]]
        expected, _ = analysis.evaluate(request)
        assert all(item[k] == v for k,v in expected.items()), path
        base = path.name[:-len("review.json")]
        image = cv2.imdecode(np.frombuffer((browser / (base+"analysis.png")).read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        assert image is not None and image.shape == (665,1260,3), path
        movie = browser / (base+"tactical.mp4")
        cap = cv2.VideoCapture(str(movie))
        count = 0
        try:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                assert frame.shape == (550,1000,3)
                count += 1
        finally:
            cap.release()
        assert count == 90, path
        with TemporaryDirectory() as folder:
            rendered = Path(folder) / "rendered.mp4"
            analysis.movie(request, index, rendered)
            assert rendered.read_bytes() == movie.read_bytes(), path
        plan = item["plans"][index]
        comparison = item.get("image_comparison")
        if comparison is not None:
            assert comparison["plan_index"]==index and comparison["target_m"]==plan["target_m"]
            if comparison["kind"]=="redraw":
                job=comparison["job"]
                assert job["frame"]==request["frame"] and job["track_id"]==request["track_id"]
                assert job["target_m"]==plan["target_m"] and job["state"]=="ready"
                assert comparison["contact_status"]=="not_verified"
                if item.get("draft_edits"):
                    assert job["binding"]==item["draft_edits"]["binding"]
                    assert sha256((browser/(base+"redraw.png")).read_bytes()).hexdigest()==job["sha256"]
                    assert item["draft_edits"]["checked"] is True
                assert all(job["verification"][k]==0 for k in (
                    "protected_changed_pixels","outside_target_changed_pixels","outside_all_edits_changed_pixels"))
        rows.append({"file":path.name, "frames":count, "target":plan["target_m"],
                     "defense":plan["defense"]["status"], "time":plan["timing"]["status"],
                     "track_quality":item["track_quality"], "evidence":item["evidence"]})
    if not rows:
        raise ValueError("No exported clip reports")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("browser", type=Path)
    parser.add_argument("analysis", type=Path, nargs="+")
    args = parser.parse_args()
    rows = verify(args.browser, [Analysis(directory) for directory in args.analysis])
    (args.browser / "artifacts.json").write_text(json.dumps(rows, indent=2)+"\n", encoding="utf-8")
    print(f"Verified {len(rows)} reports, images and animations")
