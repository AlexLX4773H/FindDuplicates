"""Each scan report holds only that scan's results. Nothing carries over from an earlier run."""
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PIL import Image

import src.web.app as webapp
from src.web.app import STATE, _run_background_scan
from src.models import DuplicateCategory, DuplicateGroup, PartialIssue

_KEYS = [
    "manga_duplicates", "manga_partials", "doujinshi_duplicates", "video_duplicates",
    "total_scanned", "loaded_report_name", "last_scan_time", "run_history",
    "status_message", "scan_progress", "active_scan_info", "is_scanning",
]


def _snapshot():
    return {key: (list(STATE[key]) if isinstance(STATE.get(key), list) else STATE.get(key)) for key in _KEYS}


def _leftover_manga_run():
    """What a finished manga run leaves in the Resolution Window."""
    old_group = DuplicateGroup(
        group_id="manga_old",
        target_type="manga",
        title="Isekai Seikatsu no Susume",
        sub_title="Chapter 1",
        category=DuplicateCategory.EXACT_DUPLICATE,
        items=[{"raw_name": "Chapter 1_f20fd0.cbz", "file_path": "/old/manga/Chapter 1_f20fd0.cbz"}],
        recommendation="Identical chapter number found.",
        recommended_keep_path="/old/manga/Chapter 1_f20fd0.cbz",
    )
    old_partial = PartialIssue(
        issue_id="part_old",
        series_name="Isekai Seikatsu no Susume",
        issue_type="fractional_overlap",
        description="Sub-chapter 1.1 coexists with consolidated Chapter 1.",
        affected_items=[],
    )
    STATE["manga_duplicates"] = [old_group]
    STATE["manga_partials"] = [old_partial]
    STATE["doujinshi_duplicates"] = []
    STATE["video_duplicates"] = []
    STATE["loaded_report_name"] = "old_manga_report.json"
    STATE["total_scanned"] = 99
    return old_group, old_partial


def _use_report_dir(report_dir: Path):
    real = webapp.load_config

    def fake():
        cfg = dict(real())
        cfg["output"] = dict(cfg.get("output") or {}, report_directory=str(report_dir))
        return cfg

    webapp.load_config = fake
    return real


def _seed_work(folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    for i, color in enumerate([(12, 34, 56), (90, 20, 140), (200, 180, 10)]):
        Image.new("RGB", (48, 48), color).save(folder / f"{i:03d}.png")


def test_doujinshi_report_does_not_include_previous_manga_run():
    saved = _snapshot()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        library = root / "doujinshi"
        _seed_work(library / "Circle A" / "Some Work")
        shutil.copytree(library / "Circle A" / "Some Work", library / "Staging" / "Some Work Copy")
        report_dir = root / "reports"
        real_config = _use_report_dir(report_dir)
        try:
            _leftover_manga_run()
            _run_background_scan("doujinshi", "exact", paths=[str(library)], manga_paths=None, doujinshi_paths=None, job_name="Isolation Probe")

            assert STATE["manga_duplicates"] == []
            assert STATE["manga_partials"] == []
            assert len(STATE["doujinshi_duplicates"]) == 1
            assert STATE["loaded_report_name"] != "old_manga_report.json"

            report = json.loads((report_dir / STATE["loaded_report_name"]).read_text(encoding="utf-8"))
            assert [group["target_type"] for group in report["duplicates"]] == ["doujinshi"]
            assert report["partials"] == []
            html = next(report_dir.glob("*.html")).read_text(encoding="utf-8")
            csv = next(report_dir.glob("*.csv")).read_text(encoding="utf-8")
            assert "Isekai Seikatsu no Susume" not in html
            assert "Isekai Seikatsu no Susume" not in csv
        finally:
            webapp.load_config = real_config
            STATE.update(saved)


def test_failed_scan_keeps_the_loaded_report():
    saved = _snapshot()
    with tempfile.TemporaryDirectory() as tmp:
        real_config = _use_report_dir(Path(tmp) / "reports")
        try:
            old_group, old_partial = _leftover_manga_run()
            # No video directories: the scan raises before producing a report.
            _run_background_scan("video", "similar", paths=[], manga_paths=None, doujinshi_paths=None, job_name="Broken Probe")

            assert STATE["active_scan_info"]["status"] == "error"
            assert STATE["manga_duplicates"] == [old_group]
            assert STATE["manga_partials"] == [old_partial]
            assert STATE["loaded_report_name"] == "old_manga_report.json"
            assert STATE["total_scanned"] == 99
        finally:
            webapp.load_config = real_config
            STATE.update(saved)


def test_ui_clears_choices_when_a_new_report_loads():
    html_path = Path(__file__).resolve().parent.parent / "src" / "web" / "templates" / "index.html"
    content = html_path.read_text(encoding="utf-8")
    assert "function resetReviewSession()" in content

    reset = re.search(r"function resetReviewSession\(\) \{(.*?)\n    \}\n", content, re.S)
    assert reset and "selectedActions = {}" in reset.group(1)

    # Every path that shows a report (finished scan, queued scans, saved report,
    # tree dump) goes through loadData, which clears choices when the report changes.
    load_data = re.search(r"async function loadData\(\) \{(.*?)\n    \}\n", content, re.S)
    assert load_data, "loadData not found"
    body = load_data.group(1)
    assert "latestState.loaded_report_name" in body
    assert "loadedReport !== reviewedReportName" in body
    assert "resetReviewSession()" in body

    fetch_state = re.search(r"async function fetchState\(\) \{(.*?)\n    \}\n", content, re.S)
    assert fetch_state and "reviewedReportName === undefined" in fetch_state.group(1)


if __name__ == "__main__":
    test_doujinshi_report_does_not_include_previous_manga_run()
    test_failed_scan_keeps_the_loaded_report()
    test_ui_clears_choices_when_a_new_report_loads()
    print("ok")
