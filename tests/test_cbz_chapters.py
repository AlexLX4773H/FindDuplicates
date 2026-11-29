""".cbz chapters are numbered from the bare name and compared by the images inside the archive."""
import json
import os
import sys
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PIL import Image, ImageDraw

from src.detector import detect_manga_duplicates, retain_visual_matches
from src.image_hasher import get_images_in_archive
from src.parser import parse_manga_chapter_name
from src.scanner import scan_manga_directory
from src.web.app import _cached_report_meta
from src.web.jobs import ScanJobCreatePayload, job_manager


def _page(color, mark) -> bytes:
    img = Image.new("RGB", (160, 220), color)
    ImageDraw.Draw(img).rectangle(mark, fill=(255, 255, 255))
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def _cbz(path: Path, pages, padded: bool):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for i, data in enumerate(pages, start=1):
            name = f"{i:03d}.jpg" if padded else f"{i}.jpg"
            z.writestr(name, data)


def test_archive_extension_does_not_hide_the_chapter_number():
    cases = {
        "Solo Leveling - 012.cbz": 12.0,
        "Title_013.cbz": 13.0,
        "Chapter 7.zip": 7.0,
        "Ch. 12.5.cbz": 12.5,
    }
    for name, expected in cases.items():
        item = parse_manga_chapter_name(name, "Series", f"/lib/Series/{name}")
        assert item.chapter_num == expected, name
        assert item.raw_name == name
        assert item.is_archive

    hashed = parse_manga_chapter_name("Ch. 5_48a245.cbz", "Series", "/lib/Series/Ch. 5_48a245.cbz")
    assert hashed.chapter_num == 5.0
    assert hashed.hash_id == "48a245"


def test_archive_pages_are_in_numeric_order():
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "ch.cbz"
        _cbz(archive, [_page((30, 30, 30), (0, 0, 10, 10))] * 12, padded=False)
        assert get_images_in_archive(archive) == [f"{i}.jpg" for i in range(1, 13)]


def test_name_and_hash_compares_images_inside_cbz():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "Manga"
        series = root / "Example Series"
        # Twelve distinct story pages, so a page-order mix-up would show as a mismatch.
        story = [(10 + i * 8, 20 + i * 10, 70 + i * 6, 90 + i * 9) for i in range(12)]
        same_art = [_page((30, 30, 30), mark) for mark in story]
        other_art = [_page((180, 40, 40), (i * 10, i * 15, 150, 200)) for i in range(12)]

        _cbz(series / "GroupA - 001.cbz", same_art, padded=False)
        _cbz(series / "[GroupB] Ch. 1.cbz", same_art, padded=True)
        _cbz(series / "GroupC - 001.cbz", other_art, padded=True)

        chapters = scan_manga_directory(root)
        assert len(chapters) == 3
        assert all(c.chapter_num == 1.0 for c in chapters), [(c.raw_name, c.chapter_num) for c in chapters]
        assert all(c.page_count == 12 for c in chapters)

        name_groups = detect_manga_duplicates(chapters)
        assert len(name_groups) == 1
        assert len(name_groups[0].items) == 3

        kept = retain_visual_matches(name_groups, threshold=12)
        assert len(kept) == 1
        names = {it["raw_name"] for it in kept[0].items}
        assert names == {"GroupA - 001.cbz", "[GroupB] Ch. 1.cbz"}
        assert kept[0].hamming_distance is not None and kept[0].hamming_distance <= 12


def test_job_stores_last_run_duration():
    job = job_manager.create_job(ScanJobCreatePayload(
        name="Duration Probe",
        target_type="manga",
        paths=["/tmp/duration-probe"],
        mode="name",
    ))
    try:
        job_manager.update_job_run_status(job["id"], status="running")
        assert job_manager.get_job(job["id"]).get("last_duration_seconds") is None

        job_manager.update_job_run_status(job["id"], status="completed", duplicates_count=3, duration_seconds=12.3)
        stored = job_manager.get_job(job["id"])
        assert stored["last_status"] == "completed"
        assert stored["last_duration_seconds"] == 12.3
    finally:
        job_manager.delete_job(job["id"])


def test_report_metadata_carries_duration():
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "probe_report.json"
        report.write_text(json.dumps({
            "metadata": {"job_name": "Probe", "duration_seconds": 193.49},
            "summary": {"total_scanned": 4},
            "duplicates": [],
            "partials": [],
        }), encoding="utf-8")
        meta = _cached_report_meta(report)
        assert meta["duration_seconds"] == 193.49
        assert meta["job_name"] == "Probe"

        legacy = Path(tmp) / "legacy_report.json"
        legacy.write_text(json.dumps({"metadata": {}, "duplicates": [], "partials": []}), encoding="utf-8")
        assert _cached_report_meta(legacy)["duration_seconds"] is None
