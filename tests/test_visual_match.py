"""Visual scans keep only chapters whose story pages match."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PIL import Image, ImageDraw

from src.detector import detect_exact_hash_duplicates, detect_visual_duplicates, retain_visual_matches
from src.image_hasher import verify_chapter_similarity
from src.models import DuplicateCategory, DuplicateGroup


def _chapter(folder: Path, color, marks):
    folder.mkdir(parents=True)
    for i, mark in enumerate(marks):
        img = Image.new("RGB", (160, 220), color)
        draw = ImageDraw.Draw(img)
        draw.rectangle(mark, fill=(255, 255, 255))
        img.save(folder / f"{i:03d}.jpg", quality=95)


def test_visual_scan_drops_name_only_collisions():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        same_a = root / "GroupA_Ch.1"
        same_b = root / "GroupB_Ch.1"
        other = root / "GroupC_Ch.1"
        # Shared story pages. Different first page, which is the usual credits card.
        story = [(20, 40, 80, 140), (30, 80, 120, 180), (10, 20, 70, 90), (40, 100, 140, 200)]
        _chapter(same_a, (30, 30, 30), [(0, 0, 160, 40)] + story)
        _chapter(same_b, (30, 30, 30), [(0, 0, 40, 220)] + story)
        _chapter(other, (180, 40, 40), [(i * 10, i * 15, 150, 200) for i in range(5)])

        match, dist, expl = verify_chapter_similarity(str(same_a), str(same_b))
        assert match, expl
        assert dist <= 12

        mismatch, _, expl_bad = verify_chapter_similarity(str(same_a), str(other))
        assert not mismatch, expl_bad

        group = DuplicateGroup(
            group_id="manga_test",
            target_type="manga",
            title="Example",
            sub_title="Chapter 1",
            category=DuplicateCategory.ALTERNATIVE_SCANLATION,
            items=[
                {"raw_name": "GroupA", "file_path": str(same_a), "page_count": 5},
                {"raw_name": "GroupB", "file_path": str(same_b), "page_count": 5},
                {"raw_name": "GroupC", "file_path": str(other), "page_count": 5},
            ],
            recommendation="Multiple scanlation groups found.",
            recommended_keep_path=str(same_a),
        )
        kept = retain_visual_matches([group])
        assert len(kept) == 1
        names = {it["raw_name"] for it in kept[0].items}
        assert names == {"GroupA", "GroupB"}
        assert "Visual match verified" in kept[0].recommendation
        assert kept[0].hamming_distance is not None and kept[0].hamming_distance <= 12


def test_visual_similarity_ignores_chapter_names():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        story = [(20, 40, 80, 140), (30, 80, 120, 180), (10, 20, 70, 90), (40, 100, 140, 200)]
        same_a = root / "not_a_chapter_name"
        same_b = root / "completely_different_folder"
        other = root / "different_artwork"
        _chapter(same_a, (30, 30, 30), [(0, 0, 160, 40)] + story)
        _chapter(same_b, (30, 30, 30), [(0, 0, 40, 220)] + story)
        _chapter(other, (180, 40, 40), [(i * 10, i * 15, 150, 200) for i in range(5)])

        items = [
            {"raw_name": "not-chapter-10", "series_name": "Example", "chapter_num": None, "file_path": str(same_a), "page_count": 5, "file_size_bytes": 1},
            {"raw_name": "misc_extra", "series_name": "Example", "chapter_num": 99, "file_path": str(same_b), "page_count": 5, "file_size_bytes": 2},
            {"raw_name": "other-art", "series_name": "Example", "chapter_num": 1, "file_path": str(other), "page_count": 5, "file_size_bytes": 1},
        ]
        groups = detect_visual_duplicates(items, target_type="manga")
        assert len(groups) == 1, groups
        names = {it["raw_name"] for it in groups[0].items}
        assert names == {"not-chapter-10", "misc_extra"}
        assert groups[0].category == DuplicateCategory.VISUAL_MATCH
        assert "Hamming distance" in groups[0].recommendation


def test_exact_hash_rejects_reencoded_images():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        marks = [(20, 40, 80, 140), (30, 80, 120, 180), (10, 20, 70, 90)]
        source = root / "source"
        _chapter(source, (40, 90, 140), marks)
        identical = root / "identical_copy"
        shutil.copytree(source, identical)
        reencoded = root / "reencoded"
        reencoded.mkdir()
        for image_path in source.glob("*.jpg"):
            with Image.open(image_path) as img:
                img.save(reencoded / image_path.name, quality=35)

        items = [
            {"raw_name": "copy-a", "series_name": "Example", "file_path": str(source), "page_count": 3, "file_size_bytes": 100},
            {"raw_name": "copy-b", "series_name": "Somewhere Else", "file_path": str(identical), "page_count": 3, "file_size_bytes": 100},
            {"raw_name": "softer-jpeg", "series_name": "Example", "file_path": str(reencoded), "page_count": 3, "file_size_bytes": 40},
        ]
        exact = detect_exact_hash_duplicates(items, target_type="manga")
        assert len(exact) == 1, exact
        exact_names = {it["raw_name"] for it in exact[0].items}
        assert exact_names == {"copy-a", "copy-b"}
        assert "Byte-identical" in exact[0].recommendation

        visual = detect_visual_duplicates(items, target_type="manga")
        assert len(visual) == 1, visual
        visual_names = {it["raw_name"] for it in visual[0].items}
        assert visual_names == {"copy-a", "softer-jpeg"}


def _page(seed: int) -> Image.Image:
    """A page whose dHash is set by a seeded 9x8 grid, so two seeds differ by about 32 bits."""
    import random

    rng = random.Random(seed)
    img = Image.new("L", (180, 160))
    draw = ImageDraw.Draw(img)
    for row in range(8):
        for col in range(9):
            draw.rectangle((col * 20, row * 20, col * 20 + 19, row * 20 + 19), fill=rng.randrange(256))
    return img.convert("RGB")


def _work(folder: Path, seeds):
    folder.mkdir(parents=True)
    for i, seed in enumerate(seeds):
        _page(seed).save(folder / f"{i:03d}.png")


def _doujin_item(name: str, folder: Path, pages: int) -> dict:
    return {"raw_name": name, "work_name": name, "file_path": str(folder), "page_count": pages, "file_size_bytes": pages}


def test_shared_sample_pages_are_not_a_match():
    # Same uploader: cover, credits and end card are shared. Pages 2-8 are different stories.
    # The old check sampled pages 1, 5 and 9, so two of three matched and the median was 0.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        work_a = root / "7 - Graduation"
        work_b = root / "9 - Sotsugyou"
        _work(work_a, [1, 2] + list(range(100, 107)) + [3])
        _work(work_b, [1, 2] + list(range(200, 207)) + [3])

        match, _dist, expl = verify_chapter_similarity(str(work_a), str(work_b))
        assert not match, expl

        items = [_doujin_item("7 - Graduation", work_a, 10), _doujin_item("9 - Sotsugyou", work_b, 10)]
        assert detect_visual_duplicates(items, target_type="doujinshi") == []

        group = DuplicateGroup(
            group_id="doujin_test",
            target_type="doujinshi",
            title="Graduation",
            sub_title="Uncredited",
            category=DuplicateCategory.CROSS_DIRECTORY,
            items=items,
            recommendation="Identical work found in multiple locations.",
            recommended_keep_path=str(work_a),
        )
        assert retain_visual_matches([group]) == []


def test_sixty_percent_threshold():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        base = root / "base"
        six = root / "six_shared"
        five = root / "five_shared"
        _work(base, list(range(10)))
        _work(six, list(range(6)) + [300, 301, 302, 303])
        _work(five, list(range(5)) + [400, 401, 402, 403, 404])

        match, _dist, expl = verify_chapter_similarity(str(base), str(six))
        assert match, expl
        assert "6/10 pages match (60%)" in expl, expl

        no_match, _dist, expl_bad = verify_chapter_similarity(str(base), str(five))
        assert not no_match, expl_bad

        items = [
            _doujin_item("base", base, 10),
            _doujin_item("six", six, 10),
            _doujin_item("five", five, 10),
        ]
        groups = detect_visual_duplicates(items, target_type="doujinshi")
        assert len(groups) == 1, groups
        assert {it["raw_name"] for it in groups[0].items} == {"base", "six"}
        assert "pages match" in groups[0].recommendation


def test_extra_pages_lower_the_ratio():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        base = root / "base"
        plus_two = root / "plus_two_credits"
        plus_many = root / "plus_fourteen_omake"
        _work(base, list(range(20)))
        _work(plus_two, list(range(20)) + [500, 501])
        _work(plus_many, list(range(20)) + list(range(600, 614)))

        match, _dist, expl = verify_chapter_similarity(str(base), str(plus_two))
        assert match, expl  # 20/22 = 91%

        no_match, _dist, expl_bad = verify_chapter_similarity(str(base), str(plus_many))
        assert not no_match, expl_bad  # 20/34 = 59%


def test_split_pages_are_found_inside_the_whole_chapter():
    from src.image_hasher import verify_pages_contained

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        whole = root / "Chapter 7"
        part = root / "Chapter 7.1"
        omake = root / "Chapter 7.1 Omake"
        _work(whole, list(range(20)))
        _work(part, list(range(6)))
        _work(omake, [900])

        contained, dist, expl = verify_pages_contained(str(part), str(whole))
        assert contained, expl
        assert dist <= 12
        assert "6/6 pages found in the whole chapter (100%)" in expl, expl

        # The duplicate rule counts against the longer release, so 6 of 20 pages fails it.
        same, _dist, _expl = verify_chapter_similarity(str(part), str(whole))
        assert not same

        not_contained, _dist, expl_bad = verify_pages_contained(str(omake), str(whole))
        assert not not_contained, expl_bad
        assert "0/1 pages found" in expl_bad, expl_bad


def _chapter_item(series: str, num: float, folder: Path, pages: int):
    from src.models import ChapterItem

    return ChapterItem(
        raw_name=folder.name, series_name=series, chapter_num=num, chapter_raw=f"{num:g}",
        page_count=pages, file_path=str(folder), is_archive=False,
    )


def test_name_and_hash_partials_keep_only_splits_with_matching_pages():
    from src.detector import detect_manga_partials

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        layout = {
            5.0: list(range(500, 514)),
            5.1: [900],  # one-page omake, unrelated art
            7.0: list(range(700, 720)),
            7.1: list(range(700, 710)) + [950],  # first half plus a credits page
            7.2: list(range(710, 720)),
            7.3: [960, 961],  # omake
            12.0: list(range(1200, 1212)),
            12.5: list(range(1200, 1206)),  # a real half chapter
        }
        chapters = []
        for num, seeds in layout.items():
            folder = root / f"Chapter {num:g}"
            _work(folder, seeds)
            chapters.append(_chapter_item("Siscon Test", num, folder, len(seeds)))

        logs = []
        issues = detect_manga_partials(chapters, check_mode="image", progress_callback=lambda m, l="HASH": logs.append((m, l)))
        cards = {round(i.affected_items[0]["chapter_num"]): i for i in issues if i.issue_type == "fractional_overlap"}
        assert set(cards) == {7, 12}, [i.description for i in issues]

        seven = cards[7]
        assert [it["chapter_num"] for it in seven.affected_items] == [7.0, 7.1, 7.2]
        assert "7.1, 7.2" in seven.description and "7.3" not in seven.description
        assert "[Visual Verification:" in seven.description
        assert [it["chapter_num"] for it in cards[12].affected_items] == [12.0, 12.5]

        assert any("5.1" in m and "different artwork" in m and l == "WARN" for m, l in logs), logs
        assert any(m.startswith("Partials visual check:") for m, _ in logs), logs

        # Name checks are unchanged: every sub-chapter is reported, .5 chapters are skipped.
        by_name = {round(i.affected_items[0]["chapter_num"]): i for i in detect_manga_partials(chapters, check_mode="name")
                   if i.issue_type == "fractional_overlap"}
        assert set(by_name) == {5, 7}
        assert "7.1, 7.2, 7.3" in by_name[7].description


def test_name_and_hash_low_page_count_needs_matching_pages():
    from src.detector import detect_manga_partials

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        full = root / "Chapter 46_a1b2c3"
        subset = root / "Chapter 46 - preview cut"
        unrelated = root / "Chapter 46 - other series"
        _work(full, list(range(4600, 4610)))
        _work(subset, list(range(4600, 4605)))
        _work(unrelated, list(range(4700, 4704)))
        chapters = [
            _chapter_item("Stepmother Friends", 46.0, full, 10),
            _chapter_item("Stepmother Friends", 46.0, subset, 5),
            _chapter_item("Stepmother Friends", 46.0, unrelated, 4),
        ]

        issues = [i for i in detect_manga_partials(chapters, check_mode="image") if i.issue_type == "low_page_count"]
        assert len(issues) == 1, [i.description for i in issues]
        items = issues[0].affected_items
        assert [it["raw_name"] for it in items] == [full.name, subset.name]
        assert [it["partial_role"] for it in items] == ["full", "short"]
        assert "[Visual Verification:" in issues[0].description

        only_unrelated = [i for i in detect_manga_partials([chapters[0], chapters[2]], check_mode="image")
                          if i.issue_type == "low_page_count"]
        assert only_unrelated == []

        by_name = [i for i in detect_manga_partials(chapters, check_mode="name") if i.issue_type == "low_page_count"]
        assert [it["raw_name"] for it in by_name[0].affected_items] == [full.name, subset.name, unrelated.name]


if __name__ == "__main__":
    test_visual_scan_drops_name_only_collisions()
    test_visual_similarity_ignores_chapter_names()
    test_exact_hash_rejects_reencoded_images()
    test_shared_sample_pages_are_not_a_match()
    test_sixty_percent_threshold()
    test_extra_pages_lower_the_ratio()
    print("ok")
