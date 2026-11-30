"""
Duplicate & Partial Chapter Detection Engine
Applies tailored duplicate detection algorithms:
- Manga: Intra-series grouping (chapter numbers, scanlator variations, fractional overlaps).
- Doujinshi: Global cross-directory matching (artist + title normalization, tag preferences).
"""

import os
import uuid
from collections import defaultdict
from pathlib import Path
from typing import List, Dict, Tuple, Any, Optional
from src.models import ChapterItem, DoujinshiWork, DuplicateGroup, DuplicateCategory, PartialIssue


# ==============================================================================
# Manga Detection Engine (Intra-Series Scope)
# ==============================================================================

def detect_manga_duplicates(chapters: List[ChapterItem]) -> List[DuplicateGroup]:
    """
    Finds duplicate chapters strictly within each manga/manhwa series.
    """
    # Group by (normalized_series_name, chapter_num)
    grouped: Dict[Tuple[str, float], List[ChapterItem]] = defaultdict(list)
    for ch in chapters:
        if ch.chapter_num is not None:
            grouped[(ch.series_name.lower(), ch.chapter_num)].append(ch)

    duplicate_groups: List[DuplicateGroup] = []

    for (series_key, ch_num), items in grouped.items():
        if len(items) > 1:
            series_display = items[0].series_name or series_key
            groups_seen = set(ch.scanlator_group for ch in items if ch.scanlator_group)
            has_fixed = any(ch.is_fixed for ch in items)
            has_hq = any(ch.is_hq for ch in items)
            has_v2 = any(ch.is_version_upgrade for ch in items)

            # Determine category and recommended keeper
            if has_fixed or has_hq or has_v2:
                category = DuplicateCategory.VERSION_UPGRADE
                # Choose the fixed / HQ / v2 version
                keeper = next((ch for ch in items if ch.is_fixed or ch.is_hq or ch.is_version_upgrade), items[0])
                rec = f"Version upgrade detected. Keep '{keeper.raw_name}' and archive earlier release."
            elif len(groups_seen) > 1:
                category = DuplicateCategory.ALTERNATIVE_SCANLATION
                # Prefer one with highest page count or larger file size
                keeper = max(items, key=lambda c: (c.page_count, c.file_size_bytes))
                rec = f"Multiple scanlation groups found ({', '.join(groups_seen)}). Review translation quality."
            else:
                category = DuplicateCategory.EXACT_DUPLICATE
                keeper = items[0]
                rec = "Identical chapter number found. Safe to keep one and archive duplicates."

            duplicate_groups.append(
                DuplicateGroup(
                    group_id=f"manga_{uuid.uuid4().hex[:8]}",
                    target_type="manga",
                    title=series_display,
                    sub_title=f"Chapter {ch_num:g}",
                    category=category,
                    items=[c.to_dict() for c in items],
                    recommendation=rec,
                    recommended_keep_path=keeper.file_path or keeper.raw_name
                )
            )

    return duplicate_groups


def retain_visual_matches(groups: List[DuplicateGroup], threshold: int = 12, progress_callback=None) -> List[DuplicateGroup]:
    """
    Image scans start from the name detector, then keep only releases whose
    story pages are the same artwork. Name collisions with different pages
    are left out of the visual report.
    """
    from src.image_hasher import MIN_PAGE_MATCH_RATIO, cluster_visually_matching_items

    def log(message: str, level: str = "HASH") -> None:
        if progress_callback:
            progress_callback(message, level)

    kept: List[DuplicateGroup] = []
    different = 0
    unreadable = 0
    log(
        f"Visually checking {len(groups)} name-matched groups "
        f"(every page, Hamming <= {threshold}, at least {round(MIN_PAGE_MATCH_RATIO * 100)}% of pages must match)...",
        "HASH",
    )

    for group in groups:
        clusters, status = cluster_visually_matching_items(group.items, threshold)
        label = f"{group.title} {group.sub_title}".strip()
        if status == "unreadable":
            unreadable += 1
            log(f"Could not read page images for '{label}'. Left out of the visual report.", "WARN")
            continue
        if status != "matched" or not clusters:
            different += 1
            log(f"Artwork differs for '{label}'. Name match only, not a visual duplicate.", "WARN")
            continue

        for items, dist, expl in clusters:
            keeper = group.recommended_keep_path
            if not any((it.get("file_path") or it.get("raw_name")) == keeper for it in items):
                keeper = max(items, key=lambda it: (it.get("page_count") or 0, it.get("file_size_bytes") or 0)).get("file_path") or items[0].get("raw_name", "")
            base = group.recommendation.split(" [Visual Verification:")[0].strip()
            kept.append(
                DuplicateGroup(
                    group_id=f"visual_{uuid.uuid4().hex[:8]}",
                    target_type=group.target_type,
                    title=group.title,
                    sub_title=group.sub_title,
                    category=group.category,
                    items=items,
                    recommendation=f"{base} [Visual Verification: {expl}]",
                    recommended_keep_path=keeper,
                    hamming_distance=dist,
                )
            )
            log(f"Visual match in '{label}': {len(items)} releases, Hamming {dist}.", "SUCCESS")

    log(
        f"Visual report: {len(kept)} matching groups. Dropped {different} name-only groups and {unreadable} groups with unreadable images.",
        "SUCCESS" if kept else "WARN",
    )
    return kept


def _is_whole_number(value: Any) -> bool:
    try:
        return float(value).is_integer()
    except (TypeError, ValueError):
        return False


def partial_issue_has_pair(issue_type: str, affected_items: List[Dict[str, Any]]) -> bool:
    """
    A partials card is only useful when the full release is shown next to the partial one.
    Missing-chapter cards have no files. Split cards need a whole chapter and a split part.
    Every other card needs at least two different files.
    """
    if issue_type == "missing_chapters":
        return True
    items = [it for it in (affected_items or []) if isinstance(it, dict)]
    paths = {it.get("file_path") or it.get("raw_name") or it.get("work_name") for it in items}
    paths.discard(None)
    paths.discard("")
    if len(paths) < 2:
        return False
    if issue_type == "fractional_overlap":
        numbers = [it.get("chapter_num") for it in items if it.get("chapter_num") is not None]
        return any(_is_whole_number(n) for n in numbers) and any(not _is_whole_number(n) for n in numbers)
    return True


def _verification_note(entries: List[Tuple[str, str]]) -> str:
    """' [Visual Verification: ...]' for the releases a partial card kept."""
    if not entries:
        return ""
    prefix = "Visual match verified: "
    if len(entries) == 1:
        return f" [Visual Verification: {entries[0][1].removeprefix(prefix)}]"
    listed = "; ".join(f"{label}: {expl.removeprefix(prefix)}" for label, expl in entries)
    return f" [Visual Verification: {listed}]"


def detect_manga_partials(
    chapters: List[ChapterItem],
    min_page_ratio: float = 0.60,
    check_mode: str = "name",
    progress_callback=None,
) -> List[PartialIssue]:
    """
    Identifies partial or fragmented chapters within each manga:
    1. Fractional sub-chapters (e.g. 10.1, 10.2) coexisting with full chapter (10.0).
    2. Chapters with suspiciously low page counts compared to peer releases.
    3. Chapters flagged with incomplete/sample keywords, shown next to an
       unflagged release of the same chapter.

    Every card lists the full release next to the partial one. A partial
    release with nothing to compare it with is logged and left out.

    check_mode == "name": chapter numbers and page counts only. Chapters ending
    in .5 (1.5, 12.5) are usually volume specials/omake and are skipped.
    check_mode == "image" (Name and Hash): every sub-chapter, .5 included, and
    every short release must have at least 60% of its own pages inside a fuller
    release of the same chapter. Releases with different artwork (omake, extras)
    or unreadable pages are left out of the report and logged.

    Each visual check reports progress before it reads any pages, so a
    cancel raised by the progress callback stops the scan between checks.
    """
    visual = check_mode == "image"

    def log(message: str, level: str) -> None:
        if progress_callback:
            progress_callback(message, level)

    issues: List[PartialIssue] = []
    series_map: Dict[str, List[ChapterItem]] = defaultdict(list)
    for ch in chapters:
        series_map[ch.series_name.lower()].append(ch)

    def chapters_by_number(items: List[ChapterItem]) -> Dict[float, List[ChapterItem]]:
        num_to_ch: Dict[float, List[ChapterItem]] = defaultdict(list)
        for ch in items:
            if ch.chapter_num is not None:
                num_to_ch[ch.chapter_num].append(ch)
        return num_to_ch

    def short_releases(ch_list: List[ChapterItem]) -> List[ChapterItem]:
        if len(ch_list) < 2:
            return []
        max_pages = max(c.page_count for c in ch_list)
        if max_pages < 10:
            return []
        return [c for c in ch_list if c.page_count > 0 and (c.page_count / max_pages) < min_page_ratio]

    def flagged_pairs(ch_list: List[ChapterItem]) -> Tuple[List[ChapterItem], List[ChapterItem]]:
        """
        (full releases, flagged releases) of one chapter, full releases longest first.
        A flagged release that is also short belongs to the low page count card.
        """
        short_ids = {id(c) for c in short_releases(ch_list)}
        full = sorted((c for c in ch_list if not c.is_partial), key=lambda c: -c.page_count)
        flagged = [c for c in ch_list if c.is_partial and id(c) not in short_ids]
        return full, flagged

    numbered = {key: chapters_by_number(items) for key, items in series_map.items()}

    stats = {"done": 0, "total": 0, "kept": 0, "different": 0, "unreadable": 0}
    if visual:
        for num_to_ch in numbered.values():
            parents = {int(n) for n in num_to_ch if n.is_integer()}
            stats["total"] += sum(
                len(releases) for n, releases in num_to_ch.items() if not n.is_integer() and int(n) in parents
            )
            stats["total"] += sum(len(short_releases(releases)) for releases in num_to_ch.values())
            for releases in num_to_ch.values():
                full, flagged = flagged_pairs(releases)
                if full:
                    stats["total"] += len(flagged)

    def find_container(
        part: ChapterItem, candidates: List[ChapterItem], series_display: str, label: str, against: str, kind: str
    ) -> Optional[Tuple[ChapterItem, str]]:
        """First candidate whose pages contain the part's pages. Logs why a part is dropped."""
        from src.image_hasher import _NO_DEPS, _UNREADABLE, verify_pages_contained

        stats["done"] += 1
        done, total = stats["done"], stats["total"]
        level = "HASH" if done in (1, total) or done % 25 == 0 else "PROGRESS"
        log(f"Visually checking partials {done}/{total}: {series_display} {label} against {against}", level)

        mismatch = ""
        for whole in candidates:
            try:
                contained, _dist, expl = verify_pages_contained(part.file_path, whole.file_path)
            except Exception:
                continue
            if contained:
                stats["kept"] += 1
                return whole, expl
            if expl not in (_UNREADABLE, _NO_DEPS) and not mismatch:
                mismatch = expl

        if mismatch:
            stats["different"] += 1
            log(
                f"'{part.raw_name}' ({series_display} {label}) has different artwork from {against} "
                f"({mismatch}). Not a {kind}; left out of the partials report.",
                "WARN",
            )
        else:
            stats["unreadable"] += 1
            log(
                f"Could not read page images for '{part.raw_name}' ({series_display} {label}). "
                "Left out of the partials report.",
                "WARN",
            )
        return None

    for series_key, items in series_map.items():
        series_display = items[0].series_name or series_key
        num_to_ch = numbered[series_key]

        # 1. Fractional sub-chapters coexisting with full chapter
        integers_present = set(int(n) for n in num_to_ch.keys() if n.is_integer())
        decimals_present = set(n for n in num_to_ch.keys() if not n.is_integer())

        # One issue per parent chapter: Chapter 1 with 1.1 and 1.2 is a single card.
        splits_by_parent: Dict[int, List[float]] = defaultdict(list)
        for dec in sorted(decimals_present):
            parent_int = int(dec)
            if parent_int not in integers_present:
                continue
            if not visual and round(dec % 1.0, 4) == 0.5:
                # By name, .5 chapters are treated as volume specials/omake, not splits.
                continue
            splits_by_parent[parent_int].append(dec)

        for parent_int in sorted(splits_by_parent):
            split_nums = splits_by_parent[parent_int]
            full_chapters = num_to_ch.get(float(parent_int), [])
            split_chapters = [c for dec in split_nums for c in num_to_ch.get(dec, [])]
            verification = ""
            if visual:
                kept_splits: List[ChapterItem] = []
                matched_wholes: set = set()
                entries: List[Tuple[str, str]] = []
                for split in split_chapters:
                    found = find_container(
                        split, full_chapters, series_display, f"{split.chapter_num:g}", f"Chapter {parent_int}", "split"
                    )
                    if not found:
                        continue
                    whole, expl = found
                    kept_splits.append(split)
                    matched_wholes.add(id(whole))
                    entries.append((f"{split.chapter_num:g}", expl))
                if not kept_splits:
                    continue
                full_chapters = [c for c in full_chapters if id(c) in matched_wholes]
                split_chapters = kept_splits
                split_nums = sorted({c.chapter_num for c in kept_splits})
                verification = _verification_note(entries)

            listed = ", ".join(f"{dec:g}" for dec in split_nums)
            noun = "Sub-chapter" if len(split_nums) == 1 else "Sub-chapters"
            verb = "coexists" if len(split_nums) == 1 else "coexist"
            issues.append(
                PartialIssue(
                    issue_id=f"part_{uuid.uuid4().hex[:8]}",
                    series_name=series_display,
                    issue_type="fractional_overlap",
                    description=f"{noun} {listed} {verb} with consolidated Chapter {parent_int}.{verification}",
                    affected_items=[c.to_dict() for c in (full_chapters + split_chapters)]
                )
            )

        # 2. Low page count ratio compared to duplicate releases.
        # One card per chapter: the longest release first, so the short ones can be compared with it.
        for ch_num, ch_list in num_to_ch.items():
            short = short_releases(ch_list)
            if not short:
                continue
            short_ids = {id(c) for c in short}
            others = sorted((c for c in ch_list if id(c) not in short_ids), key=lambda c: -c.page_count)
            verification = ""
            if visual:
                kept_short: List[ChapterItem] = []
                entries = []
                for c in short:
                    found = find_container(
                        c, others, series_display, f"{ch_num:g} ('{c.raw_name}')",
                        "the longer release of the same chapter", "partial copy",
                    )
                    if found:
                        kept_short.append(c)
                        entries.append((f"'{c.raw_name}'", found[1]))
                if not kept_short:
                    continue
                short = kept_short
                short_ids = {id(c) for c in short}
                verification = _verification_note(entries)

            max_pages = max(c.page_count for c in ch_list)
            companion = others[0]
            if len(short) == 1:
                description = (
                    f"Chapter '{short[0].raw_name}' has only {short[0].page_count} pages, "
                    f"while companion release '{companion.raw_name}' has {max_pages} pages."
                )
            else:
                listed = ", ".join(f"'{c.raw_name}' ({c.page_count} pages)" for c in short)
                description = (
                    f"Chapters {listed} have far fewer pages than companion release "
                    f"'{companion.raw_name}' ({max_pages} pages)."
                )
            affected = []
            for c in others + short:
                item = c.to_dict()
                if id(c) in short_ids:
                    item["partial_role"] = "short"
                elif c.page_count == max_pages:
                    item["partial_role"] = "full"
                affected.append(item)
            issues.append(
                PartialIssue(
                    issue_id=f"part_{uuid.uuid4().hex[:8]}",
                    series_name=series_display,
                    issue_type="low_page_count",
                    description=description + verification,
                    affected_items=affected,
                )
            )

        # 3. Keyword flagged ("preview", "incomplete"): shown next to an unflagged release of the same chapter.
        for ch in items:
            if ch.is_partial and ch.chapter_num is None:
                log(
                    f"'{ch.raw_name}' ({series_display}) is flagged as incomplete/sample but has no chapter "
                    "number to pair it with a full release; left out of the partials report.",
                    "WARN",
                )
        for ch_num in sorted(num_to_ch):
            full, flagged = flagged_pairs(num_to_ch[ch_num])
            if not flagged:
                continue
            if not full:
                for c in flagged:
                    log(
                        f"'{c.raw_name}' ({series_display}) is flagged as incomplete/sample but no other release "
                        f"of Chapter {ch_num:g} exists; left out of the partials report.",
                        "WARN",
                    )
                continue
            verification = ""
            if visual:
                kept_flagged: List[ChapterItem] = []
                entries = []
                for c in flagged:
                    found = find_container(
                        c, full, series_display, f"{ch_num:g} ('{c.raw_name}')",
                        "the full release of the same chapter", "partial copy",
                    )
                    if found:
                        kept_flagged.append(c)
                        entries.append((f"'{c.raw_name}'", found[1]))
                if not kept_flagged:
                    continue
                flagged = kept_flagged
                verification = _verification_note(entries)

            companion = full[0]
            pages = f" ({companion.page_count} pages)" if companion.page_count else ""
            if len(flagged) == 1:
                description = (
                    f"Chapter '{flagged[0].raw_name}' is flagged as incomplete/sample. "
                    f"Full release: '{companion.raw_name}'{pages}."
                )
            else:
                listed = ", ".join(f"'{c.raw_name}'" for c in flagged)
                description = (
                    f"Chapters {listed} are flagged as incomplete/sample. "
                    f"Full release: '{companion.raw_name}'{pages}."
                )
            affected = [dict(c.to_dict(), partial_role="full") for c in full]
            affected += [dict(c.to_dict(), partial_role="flagged") for c in flagged]
            issues.append(
                PartialIssue(
                    issue_id=f"part_{uuid.uuid4().hex[:8]}",
                    series_name=series_display,
                    issue_type="keyword_flagged",
                    description=description + verification,
                    affected_items=affected,
                )
            )

    # Last check for every card: the full release must be shown next to the partial one.
    paired: List[PartialIssue] = []
    for issue in issues:
        if partial_issue_has_pair(issue.issue_type, issue.affected_items):
            paired.append(issue)
        else:
            log(
                f"{issue.series_name}: card without a full release next to the partial one was left out "
                f"({issue.description})",
                "WARN",
            )
    issues = paired

    if visual and stats["total"]:
        log(
            f"Partials visual check: kept {stats['kept']} of {stats['total']} releases; "
            f"dropped {stats['different']} with different artwork and {stats['unreadable']} unreadable.",
            "SUCCESS" if stats["kept"] else "WARN",
        )

    return issues


def _compact_chapter_numbers(numbers: List[int]) -> str:
    """Turn sorted chapter numbers into ranges such as '3, 7–9, 15'."""
    if not numbers:
        return ""
    ranges: List[str] = []
    start = prev = numbers[0]
    for number in numbers[1:]:
        if number == prev + 1:
            prev = number
            continue
        ranges.append(str(start) if start == prev else f"{start}–{prev}")
        start = prev = number
    ranges.append(str(start) if start == prev else f"{start}–{prev}")
    return ", ".join(ranges)


def detect_missing_chapters(
    chapters: List[ChapterItem],
    progress_callback=None,
) -> List[PartialIssue]:
    """
    List whole chapter numbers missing between the first and last chapter of each series.
    Fractional chapters do not fill a gap. Nothing is selected for archive or deletion.
    """
    series_map: Dict[str, List[ChapterItem]] = defaultdict(list)
    for chapter in chapters:
        series_map[(chapter.series_name or "").lower()].append(chapter)

    issues: List[PartialIssue] = []
    for series_key, items in series_map.items():
        series_display = items[0].series_name or series_key
        whole = set()
        for chapter in items:
            number = chapter.chapter_num
            if number is None:
                continue
            if float(number).is_integer():
                whole.add(int(number))
        if len(whole) < 2:
            continue
        low, high = min(whole), max(whole)
        missing = [number for number in range(low + 1, high) if number not in whole]
        if not missing:
            continue
        listed = _compact_chapter_numbers(missing)
        issues.append(
            PartialIssue(
                issue_id=f"miss_{uuid.uuid4().hex[:8]}",
                series_name=series_display,
                issue_type="missing_chapters",
                description=f"Missing chapters: {listed}",
                affected_items=[],
            )
        )

    if progress_callback:
        progress_callback(
            f"Missing chapter check: {len(issues)} series with gaps.",
            "SUCCESS" if issues else "INFO",
        )
    return issues


# ==============================================================================
# Doujinshi Detection Engine (Global Cross-Directory Scope)
# ==============================================================================

def detect_doujinshi_duplicates(works: List[DoujinshiWork]) -> List[DuplicateGroup]:
    """
    Finds duplicate doujinshi works across the entire library.
    Matches primarily by (Artist, Title) and secondarily by Title for non-generic names.
    """
    GENERIC_WORDS = {"chapter", "vol", "readthechapter", "completed", "done", "files", "folder", "newfolder"}

    by_key: Dict[Tuple[str, str], List[DoujinshiWork]] = defaultdict(list)

    for w in works:
        if not w.clean_title or len(w.clean_title) < 4:
            continue
        art_key = w.artist.lower().replace(" ", "") if w.artist else ""
        
        # If artist is present, group by (artist, title)
        if art_key:
            by_key[(art_key, w.clean_title)].append(w)
            if w.secondary_title and len(w.secondary_title) >= 4:
                by_key[(art_key, w.secondary_title)].append(w)
        else:
            # Only match uncredited artist if title is distinctive (not generic)
            if len(w.clean_title) >= 6 and not any(w.clean_title.startswith(g) for g in GENERIC_WORDS):
                by_key[("", w.clean_title)].append(w)
                if w.secondary_title and len(w.secondary_title) >= 6 and not any(w.secondary_title.startswith(g) for g in GENERIC_WORDS):
                    by_key[("", w.secondary_title)].append(w)

    duplicate_groups: List[DuplicateGroup] = []
    seen_work_paths = set()

    for (art_key, title_key), items in by_key.items():
        # Ensure we have distinct file/folder paths (not duplicate references)
        unique_paths = set(w.file_path for w in items)
        if len(unique_paths) > 1:
            # Check if this group was already processed
            path_key = tuple(sorted(unique_paths))
            if path_key in seen_work_paths:
                continue
            seen_work_paths.add(path_key)

            first = items[0]
            display_title = first.work_name
            artist_display = first.artist or (f"Circle: {first.circle}" if first.circle else "Uncredited Artist")

            # Determine best copy to keep:
            # 1. Prefer Decensored
            # 2. Prefer Complete
            # 3. Prefer Digital
            # 4. Prefer highest page count / largest file size
            def rank_work(w: DoujinshiWork):
                score = 0
                if w.is_decensored:
                    score += 100
                if w.is_complete:
                    score += 50
                if w.is_digital:
                    score += 25
                score += (w.page_count * 2)
                score += (w.file_size_bytes // 1_000_000)
                return score

            best_keeper = max(items, key=rank_work)

            reasons = []
            if best_keeper.is_decensored:
                reasons.append("Decensored")
            if best_keeper.is_digital:
                reasons.append("Digital")
            if best_keeper.is_complete:
                reasons.append("Complete")
            reason_str = f" ({', '.join(reasons)})" if reasons else ""

            rec = (
                f"Identical work found in multiple locations. "
                f"Recommend keeping '{best_keeper.work_name}'{reason_str} and archiving duplicates."
            )

            duplicate_groups.append(
                DuplicateGroup(
                    group_id=f"doujin_{uuid.uuid4().hex[:8]}",
                    target_type="doujinshi",
                    title=display_title,
                    sub_title=artist_display,
                    category=DuplicateCategory.CROSS_DIRECTORY,
                    items=[w.to_dict() for w in items],
                    recommendation=rec,
                    recommended_keep_path=best_keeper.file_path or best_keeper.raw_name
                )
            )

    return duplicate_groups


def _item_dict(item: Any) -> Dict[str, Any]:
    if isinstance(item, dict):
        return item
    return item.to_dict()


def _keeper_path(items: List[dict]) -> str:
    best = max(items, key=lambda it: (it.get("page_count") or 0, it.get("file_size_bytes") or 0))
    return best.get("file_path") or best.get("raw_name") or ""


def _display_names(items: List[dict]) -> str:
    names = [it.get("raw_name") or it.get("work_name") or "" for it in items]
    joined = " · ".join(name for name in names if name)
    return joined[:180]


def detect_visual_duplicates(
    items: List[Any],
    target_type: str = "manga",
    threshold: int = 12,
    progress_callback=None,
) -> List[DuplicateGroup]:
    """
    Group releases whose story pages look the same.
    Chapter numbers and folder names are not used. Manga comparisons stay
    inside one series; doujinshi comparisons cover the whole scan.
    """
    from src.image_hasher import MIN_PAGE_MATCH_RATIO, cluster_by_perceptual_signature

    def log(message: str, level: str = "HASH") -> None:
        if progress_callback:
            progress_callback(message, level)

    log(
        f"Visual rule: a page matches at Hamming <= {threshold}; "
        f"at least {round(MIN_PAGE_MATCH_RATIO * 100)}% of pages must match.",
        "HASH",
    )
    if target_type == "manga":
        pools: Dict[str, List[dict]] = defaultdict(list)
        for item in items:
            data = _item_dict(item)
            pools[(data.get("series_name") or "").lower()].append(data)
        pool_list = list(pools.values())
        scope = "series"
    else:
        pool_list = [[_item_dict(item) for item in items]]
        scope = "library"

    groups: List[DuplicateGroup] = []
    log(f"Visual similarity scan across {len(pool_list)} {scope} pool(s), ignoring names...", "HASH")

    for pool in pool_list:
        if len(pool) < 2:
            continue
        label = pool[0].get("series_name") or pool[0].get("work_name") or pool[0].get("raw_name") or "items"
        log(f"Comparing {len(pool)} items in '{label}' by image similarity...", "HASH")
        for members, dist, expl in cluster_by_perceptual_signature(pool, threshold):
            if target_type == "manga":
                title = members[0].get("series_name") or "Visual match"
            else:
                title = members[0].get("work_name") or members[0].get("raw_name") or "Visual match"
            groups.append(
                DuplicateGroup(
                    group_id=f"visual_{uuid.uuid4().hex[:8]}",
                    target_type=target_type,
                    title=title,
                    sub_title=_display_names(members) or "Visual similarity",
                    category=DuplicateCategory.VISUAL_MATCH,
                    items=members,
                    recommendation=f"Artwork matches even though the names differ. [Visual Verification: {expl}]",
                    recommended_keep_path=_keeper_path(members),
                    hamming_distance=dist,
                )
            )
            log(f"Visual match in '{label}': {len(members)} items, Hamming {dist}.", "SUCCESS")

    log(
        f"Visual similarity report: {len(groups)} groups.",
        "SUCCESS" if groups else "WARN",
    )
    return groups


def detect_exact_hash_duplicates(
    items: List[Any],
    target_type: str = "manga",
    progress_callback=None,
) -> List[DuplicateGroup]:
    """
    Group folders and archives whose image bytes are identical.
    Names are ignored, and matches may span series.
    """
    from src.image_hasher import folder_content_fingerprint

    def log(message: str, level: str = "HASH") -> None:
        if progress_callback:
            progress_callback(message, level)

    log(f"Exact hash check on {len(items)} items...", "HASH")
    buckets: Dict[str, List[dict]] = defaultdict(list)
    unreadable = 0
    for item in items:
        data = _item_dict(item)
        path = data.get("file_path") or ""
        fingerprint = folder_content_fingerprint(path) if path else None
        if not fingerprint:
            unreadable += 1
            continue
        buckets[fingerprint].append(data)

    groups: List[DuplicateGroup] = []
    for members in buckets.values():
        unique: List[dict] = []
        seen = set()
        for member in members:
            path = member.get("file_path") or member.get("raw_name")
            if path in seen:
                continue
            seen.add(path)
            unique.append(member)
        if len(unique) < 2:
            continue

        series_names = {m.get("series_name") for m in unique if m.get("series_name")}
        if target_type == "manga" and len(series_names) == 1:
            title = next(iter(series_names))
        else:
            title = unique[0].get("work_name") or unique[0].get("series_name") or unique[0].get("raw_name") or "Exact match"

        groups.append(
            DuplicateGroup(
                group_id=f"exact_{uuid.uuid4().hex[:8]}",
                target_type=target_type,
                title=title,
                sub_title="Exact hash",
                category=DuplicateCategory.EXACT_DUPLICATE,
                items=unique,
                recommendation="Byte-identical image files. Safe to keep one copy.",
                recommended_keep_path=_keeper_path(unique),
            )
        )

    log(
        f"Exact hash report: {len(groups)} groups. {unreadable} items had no readable images.",
        "SUCCESS" if groups else "WARN",
    )
    return groups


def _relative_position(file_path: str, roots: Optional[List[Any]]) -> Optional[str]:
    """Work path relative to the longest configured root that contains it."""
    if not file_path:
        return None
    raw = Path(file_path)
    try:
        resolved = raw.resolve()
    except OSError:
        resolved = raw

    best_rel = None
    best_root_len = -1
    for root in roots or []:
        root_path = root if isinstance(root, Path) else Path(str(root))
        try:
            root_res = root_path.resolve()
        except OSError:
            root_res = root_path
        try:
            rel = resolved.relative_to(root_res)
        except ValueError:
            continue
        root_len = len(str(root_res))
        if root_len > best_root_len:
            best_root_len = root_len
            best_rel = rel
    if best_rel is None:
        return None
    return best_rel.as_posix()


def _position_for(data: dict, roots: Optional[List[Any]]) -> str:
    computed = _relative_position(data.get("file_path") or "", roots)
    if computed is not None:
        return computed
    existing = data.get("relative_path")
    if existing:
        return str(existing).replace("\\", "/")
    file_path = data.get("file_path") or ""
    return Path(file_path).name if file_path else ""


def _path_identity(data: dict) -> str:
    path = data.get("file_path") or data.get("raw_name") or ""
    try:
        return str(Path(path).resolve())
    except OSError:
        return path


def _hash_library(items: List[Any], label: str, progress_callback=None):
    """Hash each folder, reporting the current name before the read starts.

    The progress callback runs before the folder is read, so a cancel raised
    there stops the scan before the next folder is hashed.
    """
    from src.image_hasher import folder_content_fingerprint

    total = len(items)
    hashed = []
    for index, item in enumerate(items, start=1):
        data = _item_dict(item)
        path = data.get("file_path") or ""
        name = Path(path).name if path else (data.get("raw_name") or data.get("work_name") or "item")
        message = f"Hashing {label} {index}/{total}: {name}"
        if progress_callback:
            level = "HASH" if index == 1 or index == total or index % 25 == 0 else "PROGRESS"
            progress_callback(message, level)
        fingerprint = folder_content_fingerprint(path) if path else None
        hashed.append((data, fingerprint))
    return hashed


def detect_reference_duplicates(
    compare_items: List[Any],
    reference_items: List[Any],
    compare_roots: Optional[List[Any]] = None,
    reference_roots: Optional[List[Any]] = None,
    progress_callback=None,
) -> List[DuplicateGroup]:
    """
    Exact folder hashes in the compare directories.
    The copy whose relative path matches the reference library is the keeper.
    Reference folders are never included as archive candidates.
    """
    def log(message: str, level: str = "HASH") -> None:
        if progress_callback:
            progress_callback(message, level)

    log(
        f"Reference job: hashing {len(compare_items)} compare works and {len(reference_items)} reference works...",
        "HASH",
    )

    reference_positions: Dict[str, set] = defaultdict(set)
    for data, fingerprint in _hash_library(reference_items, "reference", progress_callback):
        if not fingerprint:
            continue
        reference_positions[fingerprint].add(_position_for(data, reference_roots))

    buckets: Dict[str, List[dict]] = defaultdict(list)
    unreadable = 0
    for data, fingerprint in _hash_library(compare_items, "compare", progress_callback):
        if not fingerprint:
            unreadable += 1
            continue
        tagged = dict(data)
        tagged["relative_path"] = _position_for(data, compare_roots)
        tagged["directory_role"] = "compare"
        buckets[fingerprint].append(tagged)

    groups: List[DuplicateGroup] = []
    for fingerprint, members in buckets.items():
        unique: List[dict] = []
        seen = set()
        for member in members:
            identity = _path_identity(member)
            if identity in seen:
                continue
            seen.add(identity)
            unique.append(member)
        if len(unique) < 2:
            continue

        ref_rels = reference_positions.get(fingerprint, set())
        matches = [member for member in unique if member.get("relative_path") in ref_rels]
        if len(matches) == 1:
            keeper = matches[0].get("file_path") or matches[0].get("raw_name") or ""
            position_matched = True
            rel = matches[0].get("relative_path")
            recommendation = (
                f"Exact folder hash. Keep the copy at reference position '{rel}' and archive the other copies."
            )
        elif len(matches) > 1:
            keeper = _keeper_path(matches)
            position_matched = True
            recommendation = (
                "Exact folder hash. Several copies share a reference relative path. "
                "Keep the largest and archive the others."
            )
        else:
            keeper = ""
            position_matched = False
            if ref_rels:
                listed = ", ".join(sorted(ref_rels))
                recommendation = (
                    f"Exact folder hash, but no compare copy is at the reference position ({listed}). Review manually."
                )
            else:
                recommendation = (
                    "Exact folder hash, but this hash is not in the reference library. Review manually."
                )

        title = unique[0].get("work_name") or unique[0].get("series_name") or unique[0].get("raw_name") or "Exact match"
        groups.append(
            DuplicateGroup(
                group_id=f"reference_{uuid.uuid4().hex[:8]}",
                target_type="doujinshi",
                title=title,
                sub_title="Reference position",
                category=DuplicateCategory.EXACT_DUPLICATE,
                items=unique,
                recommendation=recommendation,
                recommended_keep_path=keeper,
                position_matched=position_matched,
            )
        )

    log(
        f"Reference report: {len(groups)} exact groups. {unreadable} compare items had no readable images.",
        "SUCCESS" if groups else "WARN",
    )
    return groups


def _video_keeper_path(items: List[dict]) -> str:
    """Highest resolution, then the largest file."""
    def score(item: dict) -> Tuple[int, int]:
        pixels = int(item.get("width") or 0) * int(item.get("height") or 0)
        return pixels, int(item.get("file_size_bytes") or 0)

    best = max(items, key=score)
    return best.get("file_path") or best.get("raw_name") or ""


def _public_video_item(item: dict) -> dict:
    """Drop the raw frame hashes before the item is stored in a report."""
    return {
        "raw_name": item.get("raw_name") or Path(item.get("file_path") or "").name,
        "file_path": item.get("file_path") or "",
        "file_size_bytes": int(item.get("file_size_bytes") or 0),
        "duration_seconds": float(item.get("duration_seconds") or item.get("duration") or 0),
        "width": int(item.get("width") or 0),
        "height": int(item.get("height") or 0),
        "resolution": item.get("resolution") or "",
        "source_root": item.get("source_root") or "",
    }


def detect_video_duplicates(
    items: List[dict],
    cache_dir: Optional[Path] = None,
    progress_callback=None,
) -> List[DuplicateGroup]:
    """
    Group near-duplicate videos across the whole tree.
    Names are ignored. Frame hashes must be very similar and durations must be close.
    """
    from src.cache_store import resolve_cache_directory
    from src.video_hasher import FfmpegNotFoundError, cluster_video_records, ensure_ffmpeg, fingerprint_item

    def log(message: str, level: str = "HASH") -> None:
        if progress_callback:
            progress_callback(message, level)

    try:
        ensure_ffmpeg()
    except FfmpegNotFoundError as exc:
        log(str(exc), "ERROR")
        raise

    store = cache_dir if cache_dir is not None else resolve_cache_directory()
    log(f"Fingerprinting {len(items)} videos. Cache: {store}", "HASH")
    fingerprinted: List[dict] = []
    cached = 0
    unreadable = 0
    for index, item in enumerate(items, 1):
        record = fingerprint_item(item, store)
        if not record:
            unreadable += 1
            continue
        if record.get("cache_hit"):
            cached += 1
        fingerprinted.append(record)
        if index == 1 or index % 25 == 0 or index == len(items):
            log(f"Fingerprinted {index}/{len(items)} videos ({cached} from cache, {unreadable} unreadable).", "HASH")

    groups: List[DuplicateGroup] = []
    for members, dist in cluster_video_records(fingerprinted):
        public = [_public_video_item(member) for member in members]
        keeper = _video_keeper_path(public)
        title = Path(keeper).stem if keeper else (public[0].get("raw_name") or "Video match")
        groups.append(
            DuplicateGroup(
                group_id=f"video_{uuid.uuid4().hex[:8]}",
                target_type="video",
                title=title,
                sub_title="Near-duplicate video",
                category=DuplicateCategory.VISUAL_MATCH,
                items=public,
                recommendation=(
                    f"Sampled frames match across the library. "
                    f"[Visual Verification: Hamming distance: {dist}]"
                ),
                recommended_keep_path=keeper,
                hamming_distance=dist,
            )
        )
        log(f"Video match: {len(public)} files, mean Hamming {dist}.", "SUCCESS")

    log(
        f"Video similarity report: {len(groups)} groups. {unreadable} files could not be fingerprinted.",
        "SUCCESS" if groups else "WARN",
    )
    return groups
