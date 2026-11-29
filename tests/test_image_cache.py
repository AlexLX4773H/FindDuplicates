"""Image/archive hash cache: hits, invalidation, and per-kind clearing."""
import os
import sys
import time
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src import image_cache, image_hasher
from src.cache_store import cache_summary, clear_cache

PIL = pytest.importorskip("PIL.Image")


def _png(color, size=(32, 32)) -> bytes:
    img = PIL.new("RGB", size, color)
    # A gradient stripe so dHash has structure to work with.
    for x in range(size[0]):
        img.putpixel((x, 0), (x * 8 % 256, 0, 0))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def cache_dir(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    root.mkdir()
    image_cache.close()
    monkeypatch.setattr(image_cache, "resolve_cache_directory", lambda cfg=None: root)
    monkeypatch.delenv("IMAGE_CACHE_DISABLED", raising=False)
    yield root
    image_cache.close()


def _folder_chapter(base: Path) -> Path:
    chapter = base / "Chapter 1"
    chapter.mkdir()
    for i, color in enumerate(["red", "green", "blue", "white"], start=1):
        (chapter / f"{i:03d}.png").write_bytes(_png(color))
    return chapter


def _archive_chapter(base: Path) -> Path:
    archive = base / "Chapter 2.cbz"
    with zipfile.ZipFile(archive, "w") as z:
        for i, color in enumerate(["red", "green", "blue", "white"], start=1):
            z.writestr(f"{i:03d}.png", _png(color))
    return archive


def _count_calls(monkeypatch, name):
    calls = {"n": 0}
    original = getattr(image_hasher, name)

    def wrapped(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(image_hasher, name, wrapped)
    return calls


@pytest.mark.parametrize("make", [_folder_chapter, _archive_chapter])
def test_exact_fingerprint_is_cached(cache_dir, tmp_path, monkeypatch, make):
    item = make(tmp_path)
    calls = _count_calls(monkeypatch, "_compute_content_fingerprint")
    first = image_hasher.folder_content_fingerprint(str(item))
    second = image_hasher.folder_content_fingerprint(str(item))
    assert first and first == second
    assert calls["n"] == 1


@pytest.mark.parametrize("make", [_folder_chapter, _archive_chapter])
def test_perceptual_signature_is_cached(cache_dir, tmp_path, monkeypatch, make):
    item = make(tmp_path)
    calls = _count_calls(monkeypatch, "compute_perceptual_hash")
    first = image_hasher.perceptual_signature(str(item))
    hashed = calls["n"]
    assert first and hashed > 0
    second = image_hasher.perceptual_signature(str(item))
    assert second == first
    assert calls["n"] == hashed


@pytest.mark.parametrize("make", [_folder_chapter, _archive_chapter])
def test_page_hashes_are_cached(cache_dir, tmp_path, monkeypatch, make):
    item = make(tmp_path)
    calls = _count_calls(monkeypatch, "_compute_page_hashes")
    first = image_hasher.page_hashes(str(item))
    second = image_hasher.page_hashes(str(item))
    assert first and len(first) == 4 and all(first)
    assert second == first
    assert calls["n"] == 1


def test_replaced_page_invalidates_folder_entry(cache_dir, tmp_path, monkeypatch):
    chapter = _folder_chapter(tmp_path)
    first = image_hasher.folder_content_fingerprint(str(chapter))
    page = chapter / "002.png"
    page.write_bytes(_png("yellow", size=(33, 32)))
    later = time.time() + 5
    os.utime(page, (later, later))
    calls = _count_calls(monkeypatch, "_compute_content_fingerprint")
    second = image_hasher.folder_content_fingerprint(str(chapter))
    assert calls["n"] == 1
    assert second != first


def test_rewritten_archive_invalidates_entry(cache_dir, tmp_path, monkeypatch):
    archive = _archive_chapter(tmp_path)
    image_hasher.folder_content_fingerprint(str(archive))
    with zipfile.ZipFile(archive, "a") as z:
        z.writestr("005.png", _png("black"))
    later = time.time() + 5
    os.utime(archive, (later, later))
    calls = _count_calls(monkeypatch, "_compute_content_fingerprint")
    image_hasher.folder_content_fingerprint(str(archive))
    assert calls["n"] == 1


def test_disabled_cache_always_computes(cache_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_CACHE_DISABLED", "1")
    item = _archive_chapter(tmp_path)
    calls = _count_calls(monkeypatch, "_compute_content_fingerprint")
    image_hasher.folder_content_fingerprint(str(item))
    image_hasher.folder_content_fingerprint(str(item))
    assert calls["n"] == 2


def test_verify_similarity_matches_identical_chapters(cache_dir, tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    match, dist, _ = image_hasher.verify_chapter_similarity(str(_folder_chapter(a)), str(_archive_chapter(b)))
    assert match and dist == 0


def test_clear_cache_by_kind(cache_dir, tmp_path):
    item = _archive_chapter(tmp_path)
    image_hasher.folder_content_fingerprint(str(item))
    video = cache_dir / "video_fingerprints"
    video.mkdir()
    (video / "abc.json").write_text("{}", encoding="utf-8")

    summary = cache_summary(cache_dir)
    assert summary["sections"]["image"]["entry_count"] == 1
    assert summary["sections"]["video"]["file_count"] == 1

    result = clear_cache(cache_dir, kind="image")
    assert result["kind"] == "image"
    assert not list(cache_dir.glob(image_cache.IMAGE_CACHE_FILENAME + "*"))
    assert (video / "abc.json").exists()

    image_hasher.folder_content_fingerprint(str(item))
    clear_cache(cache_dir, kind="video")
    assert not video.exists()
    assert list(cache_dir.glob(image_cache.IMAGE_CACHE_FILENAME + "*"))

    clear_cache(cache_dir, kind="all")
    assert cache_summary(cache_dir)["file_count"] == 0

    with pytest.raises(ValueError):
        clear_cache(cache_dir, kind="bogus")
