"""Delete all saved reports from the Saved Reports page, and nothing else in the folder."""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import src.web.app as webapp
from src.web.app import STATE, delete_all_reports, list_reports
from src.models import DuplicateCategory, DuplicateGroup

_KEYS = [
    "manga_duplicates", "manga_partials", "doujinshi_duplicates", "video_duplicates",
    "total_scanned", "loaded_report_name", "run_history", "status_message",
]


def _snapshot():
    return {key: (list(STATE[key]) if isinstance(STATE.get(key), list) else STATE.get(key)) for key in _KEYS}


def _use_report_dir(report_dir: Path):
    real = webapp.load_config

    def fake():
        cfg = dict(real())
        cfg["output"] = dict(cfg.get("output") or {}, report_directory=str(report_dir))
        return cfg

    webapp.load_config = fake
    return real


def _write_report(report_dir: Path, stem: str, exports=(".html", ".csv")):
    (report_dir / f"{stem}.json").write_text(json.dumps({"duplicates": [], "partials": [], "metadata": {}}), encoding="utf-8")
    for ext in exports:
        (report_dir / f"{stem}{ext}").write_text("x", encoding="utf-8")


def test_delete_all_removes_every_saved_report_and_keeps_other_files():
    saved = _snapshot()
    with tempfile.TemporaryDirectory() as tmp:
        report_dir = Path(tmp) / "reports"
        report_dir.mkdir()
        _write_report(report_dir, "manga_cbz_1_20261129_140837_report")
        _write_report(report_dir, "manhwa_cbz_1_20261129_141345_report", exports=(".csv",))
        (report_dir / "scan_jobs.json").write_text("[]", encoding="utf-8")
        (report_dir / "latest_report.json").write_text("{}", encoding="utf-8")
        (report_dir / "notes.txt").write_text("keep me", encoding="utf-8")

        real_config = _use_report_dir(report_dir)
        try:
            STATE["loaded_report_name"] = "manga_cbz_1_20261129_140837_report.json"
            STATE["manga_duplicates"] = [DuplicateGroup(
                group_id="g", target_type="manga", title="t", sub_title="s",
                category=DuplicateCategory.EXACT_DUPLICATE, items=[], recommendation="r", recommended_keep_path="",
            )]
            STATE["run_history"] = [
                {"id": "run_1", "report_file": "manga_cbz_1_20261129_140837_report.json"},
                {"id": "run_2", "report_file": "manhwa_cbz_1_20261129_141345_report.json"},
            ]
            assert len(list_reports()["reports"]) == 2

            result = delete_all_reports()

            assert result["status"] == "deleted"
            assert result["deleted_reports"] == 2
            assert sorted(p.name for p in report_dir.iterdir()) == ["latest_report.json", "notes.txt", "scan_jobs.json"]
            assert list_reports()["reports"] == []
            assert STATE["loaded_report_name"] is None
            assert STATE["manga_duplicates"] == []
            assert STATE["run_history"] == []
        finally:
            webapp.load_config = real_config
            STATE.update(saved)


def test_delete_all_with_no_reports_is_harmless():
    saved = _snapshot()
    with tempfile.TemporaryDirectory() as tmp:
        report_dir = Path(tmp) / "reports"
        report_dir.mkdir()
        (report_dir / "scan_jobs.json").write_text("[]", encoding="utf-8")
        real_config = _use_report_dir(report_dir)
        try:
            result = delete_all_reports()
            assert result["status"] == "deleted"
            assert result["deleted_reports"] == 0
            assert (report_dir / "scan_jobs.json").exists()
        finally:
            webapp.load_config = real_config
            STATE.update(saved)


def test_delete_all_route_is_registered():
    routes = {(route.path, method) for route in webapp.app.routes for method in getattr(route, "methods", set())}
    assert ("/api/reports/delete-all", "POST") in routes


def test_saved_reports_page_has_delete_all_button():
    content = (Path(__file__).resolve().parent.parent / "src" / "web" / "templates" / "index.html").read_text(encoding="utf-8")
    assert 'id="btnDeleteAllReports"' in content
    assert 'onclick="deleteAllReports()"' in content

    fn = re.search(r"async function deleteAllReports\(\) \{(.*?)\n    \}\n", content, re.S)
    assert fn, "deleteAllReports not found"
    body = fn.group(1)
    assert "confirm(" in body
    assert body.index("confirm(") < body.index("/api/reports/delete-all")
    assert "loadReportsAndHistory()" in body

    listing = re.search(r"async function loadReportsAndHistory\(\) \{(.*?)\n    \}\n", content, re.S)
    assert listing and "btnDeleteAllReports" in listing.group(1)
