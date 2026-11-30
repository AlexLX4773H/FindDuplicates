"""
Visual & Perceptual Image Hashing Engine
Computes dHash / pHash for chapter pages and doujinshi covers directly from
loose image folders or streamed from .cbz / .zip archive headers without full extraction.
"""

import hashlib
import json
import math
import os
import re
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Optional, List, Dict, Tuple, Any

try:
    from PIL import Image
    import imagehash
    HAS_IMAGE_DEPS = True
except ImportError:
    HAS_IMAGE_DEPS = False

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".avif", ".bmp"}

# Two pages are the same artwork when their dHashes differ by at most this many bits.
PAGE_HAMMING_THRESHOLD = 12
# Two releases are duplicates only when this share of pages match, counted
# against the release with more pages.
MIN_PAGE_MATCH_RATIO = 0.60


def is_image_file(name: str) -> bool:
    return Path(name).suffix.lower() in IMAGE_EXTENSIONS and not Path(name).name.startswith("._")


def _natural_key(name: str) -> List[Any]:
    """Page order by number, so '2.jpg' comes before '10.jpg' and matches '002.jpg'."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def get_images_in_folder(folder_path: Path) -> List[Path]:
    """Lists sorted image paths inside a folder."""
    images = []
    try:
        if folder_path.is_dir():
            with os.scandir(folder_path) as it:
                for entry in it:
                    if entry.is_file() and is_image_file(entry.name):
                        images.append(Path(entry.path))
    except (PermissionError, OSError):
        pass
    return sorted(images, key=lambda p: _natural_key(p.name))


def _chapter_images(folder: Path) -> List[Path]:
    """Page images of a chapter folder, or of its first child folder that has pages."""
    imgs = get_images_in_folder(folder)
    if imgs:
        return imgs
    try:
        for child in folder.iterdir():
            if child.is_dir():
                sub = get_images_in_folder(child)
                if sub:
                    return sub
    except (PermissionError, OSError):
        pass
    return []


def get_images_in_archive(archive_path: Path) -> List[str]:
    """Lists sorted internal image filenames inside a zip/cbz archive."""
    images = []
    try:
        with zipfile.ZipFile(archive_path, 'r') as z:
            for name in z.namelist():
                if is_image_file(name) and not name.startswith('__MACOSX'):
                    images.append(name)
    except (zipfile.BadZipFile, OSError, PermissionError):
        pass
    return sorted(images, key=_natural_key)


def load_image_bytes(item_path: str, sub_index: int = 0) -> Optional[Tuple[bytes, Tuple[int, int]]]:
    """
    Retrieves raw image bytes and dimensions for an image at sub_index (e.g. 0 for cover).
    Works for both folder of images and .zip/.cbz archives.
    """
    p = Path(item_path)
    if not p.exists():
        return None

    if p.is_file() and p.suffix.lower() in {".cbz", ".zip"}:
        try:
            with zipfile.ZipFile(p, 'r') as z:
                img_names = [n for n in z.namelist() if is_image_file(n) and not n.startswith('__MACOSX')]
                img_names = sorted(img_names, key=_natural_key)
                if img_names and sub_index < len(img_names):
                    target_name = img_names[sub_index]
                    data = z.read(target_name)
                    if HAS_IMAGE_DEPS:
                        with Image.open(BytesIO(data)) as img:
                            dim = img.size
                    else:
                        dim = (0, 0)
                    return data, dim
        except Exception:
            return None

    elif p.is_dir():
        imgs = _chapter_images(p)
        if imgs and sub_index < len(imgs):
            try:
                target_img = imgs[sub_index]
                with open(target_img, 'rb') as f:
                    data = f.read()
                if HAS_IMAGE_DEPS:
                    with Image.open(BytesIO(data)) as img:
                        dim = img.size
                else:
                    dim = (0, 0)
                return data, dim
            except Exception:
                return None

    return None


def compute_perceptual_hash(item_path: str, page_index: int = 0, hash_type: str = "dhash") -> Optional[str]:
    """
    Computes perceptual hash string for an image page inside folder or archive.
    """
    if not HAS_IMAGE_DEPS:
        return None

    res = load_image_bytes(item_path, page_index)
    if not res:
        return None

    data, _ = res
    try:
        with Image.open(BytesIO(data)) as img:
            # Convert to RGB to avoid alpha/palette issues
            img_rgb = img.convert('RGB')
            if hash_type.lower() == "phash":
                h = imagehash.phash(img_rgb)
            else:
                h = imagehash.dhash(img_rgb)
            return str(h)
    except Exception:
        return None


def compute_hamming_distance(hash1_str: str, hash2_str: str) -> Optional[int]:
    """Calculates Hamming distance between two hex hash strings."""
    if not HAS_IMAGE_DEPS or not hash1_str or not hash2_str:
        return None
    try:
        h1 = imagehash.hex_to_hash(hash1_str)
        h2 = imagehash.hex_to_hash(hash2_str)
        return int(h1 - h2)
    except Exception:
        return None


def count_images(item_path: str) -> int:
    """How many page images a chapter folder or archive contains."""
    p = Path(item_path)
    if not p.exists():
        return 0
    if p.is_file() and p.suffix.lower() in {".cbz", ".zip"}:
        return len(get_images_in_archive(p))
    if p.is_dir():
        return len(_chapter_images(p))
    return 0


def sample_page_indices(page_count: int) -> List[int]:
    """
    Pages sampled for the quick visual prefilter. The match itself compares every page.
    The first file is often a credits or title card that differs by scanlator,
    so once a chapter has a few pages we sample the next page, the middle, and the last.
    """
    if page_count <= 0:
        return []
    if page_count == 1:
        return [0]
    if page_count == 2:
        return [0, 1]
    first = 1 if page_count >= 4 else 0
    return sorted({first, page_count // 2, page_count - 1})


_UNREADABLE = "Could not extract page images for visual comparison"
_NO_DEPS = "imagehash/Pillow libraries not installed"


def _required_matches(total: int, min_ratio: float = MIN_PAGE_MATCH_RATIO) -> int:
    """Fewest matching pages that reach min_ratio of total, e.g. 6 of 10 at 60%."""
    return max(1, math.ceil(min_ratio * total - 1e-9))


def _hash_int(digest: Optional[str]) -> Optional[int]:
    if not digest:
        return None
    try:
        return int(digest, 16)
    except (TypeError, ValueError):
        return None


def _dhash_bytes(data: bytes) -> Optional[str]:
    try:
        with Image.open(BytesIO(data)) as img:
            return str(imagehash.dhash(img.convert("RGB")))
    except Exception:
        return None


def _compute_page_hashes(item_path: str) -> List[Optional[str]]:
    """dHash of every page in reading order. A page that cannot be decoded is None."""
    p = Path(item_path)
    if p.is_file() and p.suffix.lower() in {".cbz", ".zip"}:
        try:
            with zipfile.ZipFile(p, "r") as z:
                names = sorted(
                    (n for n in z.namelist() if is_image_file(n) and not n.startswith("__MACOSX")),
                    key=_natural_key,
                )
                hashes: List[Optional[str]] = []
                for name in names:
                    try:
                        hashes.append(_dhash_bytes(z.read(name)))
                    except Exception:
                        hashes.append(None)
                return hashes
        except (zipfile.BadZipFile, OSError, PermissionError):
            return []
    if p.is_dir():
        hashes = []
        for image_path in _chapter_images(p):
            try:
                hashes.append(_dhash_bytes(image_path.read_bytes()))
            except OSError:
                hashes.append(None)
        return hashes
    return []


def page_hashes(item_path: str) -> Optional[List[Optional[str]]]:
    """
    dHash of every page of a chapter or work, in reading order.
    Cached while the files are unchanged. None when no page could be read.
    """
    if not HAS_IMAGE_DEPS or not item_path:
        return None
    from src import image_cache

    token = image_cache.content_token(item_path)
    cached = image_cache.get(item_path, "dhash_pages", token) if token else None
    if cached:
        try:
            hashes = json.loads(cached)
            if isinstance(hashes, list):
                return hashes
        except ValueError:
            pass

    hashes = _compute_page_hashes(item_path)
    if not any(hashes):
        return None
    if token:
        image_cache.put(item_path, "dhash_pages", token, json.dumps(hashes))
    return hashes


def compare_page_sets(
    hashes_a: List[Optional[str]],
    hashes_b: List[Optional[str]],
    threshold: int = PAGE_HAMMING_THRESHOLD,
    min_ratio: float = MIN_PAGE_MATCH_RATIO,
) -> Tuple[bool, float, int, str]:
    """
    Pair pages one to one, closest first, when their Hamming distance is within threshold.
    Duplicate when the paired pages reach min_ratio of the release with more pages.
    Unreadable pages count as unmatched, and one blank page can pair with only one page.
    Returns: (is_duplicate, matched share, median distance of paired pages, explanation)
    """
    total = max(len(hashes_a or []), len(hashes_b or []))
    ints_a = [(i, value) for i, value in enumerate(_hash_int(h) for h in hashes_a or []) if value is not None]
    ints_b = [(j, value) for j, value in enumerate(_hash_int(h) for h in hashes_b or []) if value is not None]
    if not ints_a or not ints_b:
        return False, 0.0, 999, _UNREADABLE

    needed_pct = round(min_ratio * 100)
    required = _required_matches(total, min_ratio)
    possible = min(len(ints_a), len(ints_b))
    if possible < required:
        return (
            False,
            possible / total,
            999,
            f"Visual mismatch: at most {possible}/{total} pages can match, needs {needed_pct}%",
        )

    dists = _pair_pages(ints_a, ints_b, threshold)
    matched = len(dists)
    ratio = matched / total
    median = dists[len(dists) // 2] if dists else 999
    summary = f"{matched}/{total} pages match ({matched * 100 // total}%)"
    if matched >= required:
        return True, ratio, median, f"Visual match verified: {summary}, Hamming distance: {median}"
    return False, ratio, median, f"Visual mismatch: {summary}, needs {needed_pct}%"


def _pair_pages(
    ints_a: List[Tuple[int, int]], ints_b: List[Tuple[int, int]], threshold: int
) -> List[int]:
    """
    Pair (index, hash) pages one to one, closest first, within threshold.
    Returns the distances of the paired pages in ascending order.
    """
    close: List[Tuple[int, int, int]] = []
    for i, a in ints_a:
        for j, b in ints_b:
            dist = (a ^ b).bit_count()
            if dist <= threshold:
                close.append((dist, i, j))
    close.sort()

    used_a: set = set()
    used_b: set = set()
    dists: List[int] = []
    for dist, i, j in close:
        if i in used_a or j in used_b:
            continue
        used_a.add(i)
        used_b.add(j)
        dists.append(dist)
    return dists


def pages_contained(
    part_hashes: List[Optional[str]],
    whole_hashes: List[Optional[str]],
    threshold: int = PAGE_HAMMING_THRESHOLD,
    min_ratio: float = MIN_PAGE_MATCH_RATIO,
) -> Tuple[bool, float, int, str]:
    """
    Whether a partial release's pages are inside a fuller release.
    Pages pair one to one as in compare_page_sets, but the share is counted
    against the partial's own pages, so a short split of a long chapter can pass.
    Unreadable pages of the partial count as unmatched.
    Returns: (is_contained, found share, median distance of paired pages, explanation)
    """
    total = len(part_hashes or [])
    ints_a = [(i, value) for i, value in enumerate(_hash_int(h) for h in part_hashes or []) if value is not None]
    ints_b = [(j, value) for j, value in enumerate(_hash_int(h) for h in whole_hashes or []) if value is not None]
    if not ints_a or not ints_b:
        return False, 0.0, 999, _UNREADABLE

    needed_pct = round(min_ratio * 100)
    required = _required_matches(total, min_ratio)
    dists = _pair_pages(ints_a, ints_b, threshold)
    found = len(dists)
    ratio = found / total
    median = dists[len(dists) // 2] if dists else 999
    summary = f"{found}/{total} pages found in the whole chapter ({found * 100 // total}%)"
    if found >= required:
        return True, ratio, median, f"Visual match verified: {summary}, Hamming distance: {median}"
    return False, ratio, median, f"Visual mismatch: {summary}, needs {needed_pct}%"


def verify_chapter_similarity(path_a: str, path_b: str, threshold: int = PAGE_HAMMING_THRESHOLD) -> Tuple[bool, int, str]:
    """
    Compare every page of two chapters or works.
    A page matches when its dHash is within threshold bits, which tolerates rescans.
    Duplicate only when at least 60% of pages match, counted against the longer
    release, so a shared cover, credits or end page never makes a match.
    Page hashes come from the cache when the files are unchanged.
    Returns: (is_duplicate, hamming_distance, explanation)
    """
    if not HAS_IMAGE_DEPS:
        return False, 999, _NO_DEPS

    pages_a = page_hashes(path_a)
    pages_b = page_hashes(path_b)
    if not pages_a or not pages_b:
        return False, 999, _UNREADABLE
    match, _ratio, dist, expl = compare_page_sets(pages_a, pages_b, threshold)
    return match, dist, expl


def verify_pages_contained(part_path: str, whole_path: str, threshold: int = PAGE_HAMMING_THRESHOLD) -> Tuple[bool, int, str]:
    """
    Check that at least 60% of a partial release's pages appear in the whole release.
    Used for split chapters (10.1 inside Chapter 10) and short releases of one chapter.
    Page hashes come from the cache when the files are unchanged.
    Returns: (is_contained, hamming_distance, explanation)
    """
    if not HAS_IMAGE_DEPS:
        return False, 999, _NO_DEPS

    part_pages = page_hashes(part_path)
    whole_pages = page_hashes(whole_path)
    if not part_pages or not whole_pages:
        return False, 999, _UNREADABLE
    contained, _ratio, dist, expl = pages_contained(part_pages, whole_pages, threshold)
    return contained, dist, expl


def _union_clusters(
    count: int, matches: Dict[Tuple[int, int], Tuple[float, int, str]]
) -> List[Tuple[List[int], int, str]]:
    """
    Join matching pairs into clusters of item indexes.
    Each cluster reports its weakest matching pair, so the shown share is a floor.
    """
    parent = list(range(count))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, j in matches:
        parent[find(i)] = find(j)

    buckets: Dict[int, List[int]] = {}
    for i in range(count):
        buckets.setdefault(find(i), []).append(i)
    links: Dict[int, List[Tuple[float, int, str]]] = {}
    for (i, _j), link in matches.items():
        links.setdefault(find(i), []).append(link)

    clusters: List[Tuple[List[int], int, str]] = []
    for root, indexes in buckets.items():
        if len(indexes) < 2:
            continue
        _ratio, dist, expl = min(links[root], key=lambda link: (link[0], -link[1]))
        clusters.append((indexes, dist, expl))
    return clusters


def cluster_visually_matching_items(
    items: List[dict], threshold: int = PAGE_HAMMING_THRESHOLD
) -> Tuple[List[Tuple[List[dict], int, str]], str]:
    """
    Split a name-matched group into clusters that share artwork.
    Status is "matched", "different", or "unreadable".
    """
    usable = [it for it in items if it.get("file_path")]
    if len(usable) < 2:
        return [], "unreadable"

    # One page list per chapter (cached on disk), then pairwise comparisons.
    pages = [page_hashes(it["file_path"]) if HAS_IMAGE_DEPS else None for it in usable]

    matches: Dict[Tuple[int, int], Tuple[float, int, str]] = {}
    compared = 0
    unreadable = 0
    for i in range(len(usable)):
        for j in range(i + 1, len(usable)):
            compared += 1
            if not HAS_IMAGE_DEPS or not pages[i] or not pages[j]:
                unreadable += 1
                continue
            match, ratio, dist, expl = compare_page_sets(pages[i], pages[j], threshold)
            if expl == _UNREADABLE:
                unreadable += 1
                continue
            if match:
                matches[(i, j)] = (ratio, dist, expl)

    clusters = [
        ([usable[i] for i in indexes], dist, expl)
        for indexes, dist, expl in _union_clusters(len(usable), matches)
    ]
    if clusters:
        return clusters, "matched"
    if compared > 0 and unreadable == compared:
        return [], "unreadable"
    return [], "different"


def perceptual_signature(item_path: str) -> Optional[List[Tuple[int, Optional[str]]]]:
    """
    dHash of three sampled pages (see sample_page_indices), computed once per chapter.
    Visual scans use it to skip pairs that share no sampled artwork before reading
    every page. The last sampled index is the final page, so it also gives the page count.
    """
    if not HAS_IMAGE_DEPS:
        return None
    from src import image_cache

    token = image_cache.content_token(item_path)
    cached = image_cache.get(item_path, "dhash_sig", token) if token else None
    if cached:
        try:
            return [(int(index), digest) for index, digest in json.loads(cached)]
        except (ValueError, TypeError):
            pass

    samples = sample_page_indices(count_images(item_path))
    if not samples:
        return None
    signature = [(index, compute_perceptual_hash(item_path, index)) for index in samples]
    if not any(digest for _, digest in signature):
        return None
    if token:
        image_cache.put(item_path, "dhash_sig", token, json.dumps(signature))
    return signature


def _samples_overlap(sample_a: List[int], sample_b: List[int], threshold: int) -> bool:
    """True when any sampled page of one release looks like any sampled page of the other."""
    return any((a ^ b).bit_count() <= threshold for a in sample_a for b in sample_b)


def cluster_by_perceptual_signature(
    items: List[dict],
    threshold: int = PAGE_HAMMING_THRESHOLD,
    min_ratio: float = MIN_PAGE_MATCH_RATIO,
) -> List[Tuple[List[dict], int, str]]:
    """
    Cluster chapters by image similarity. Names are not consulted.
    Each pair passes three checks, cheapest first:
    1. page counts close enough that min_ratio can be reached,
    2. at least one sampled page of each looks alike (cached three-page signature),
    3. at least min_ratio of all pages match (compare_page_sets).
    Every page is read only for releases that reach step 3.
    """
    usable: List[dict] = []
    samples: List[List[int]] = []
    counts: List[int] = []
    for it in items:
        path = it.get("file_path")
        if not path:
            continue
        signature = perceptual_signature(path)
        if not signature:
            continue
        sampled = [value for value in (_hash_int(digest) for _, digest in signature) if value is not None]
        if not sampled:
            continue
        usable.append(it)
        samples.append(sampled)
        counts.append(max(index for index, _ in signature) + 1)

    if len(usable) < 2:
        return []

    full_pages: Dict[int, Optional[List[Optional[str]]]] = {}

    def pages_of(k: int) -> Optional[List[Optional[str]]]:
        if k not in full_pages:
            full_pages[k] = page_hashes(usable[k]["file_path"])
        return full_pages[k]

    matches: Dict[Tuple[int, int], Tuple[float, int, str]] = {}
    order = sorted(range(len(usable)), key=lambda k: counts[k])
    for pos, i in enumerate(order):
        for j in order[pos + 1:]:
            if counts[i] < _required_matches(counts[j], min_ratio):
                break  # counts ascend, so every later release is longer still
            if not _samples_overlap(samples[i], samples[j], threshold):
                continue
            pages_i, pages_j = pages_of(i), pages_of(j)
            if not pages_i or not pages_j:
                continue
            match, ratio, dist, expl = compare_page_sets(pages_i, pages_j, threshold, min_ratio)
            if match:
                matches[(min(i, j), max(i, j))] = (ratio, dist, expl)

    return [
        ([usable[k] for k in indexes], dist, expl)
        for indexes, dist, expl in _union_clusters(len(usable), matches)
    ]


def _image_payloads(item_path: str) -> List[Tuple[str, bytes]]:
    """Image files in a chapter folder or archive, as (relative name, bytes)."""
    p = Path(item_path)
    if not p.exists():
        return []

    if p.is_file() and p.suffix.lower() in {".cbz", ".zip"}:
        payloads: List[Tuple[str, bytes]] = []
        try:
            with zipfile.ZipFile(p, "r") as z:
                for name in z.namelist():
                    if is_image_file(name) and not name.startswith("__MACOSX"):
                        payloads.append((name.replace("\\", "/"), z.read(name)))
        except (zipfile.BadZipFile, OSError, PermissionError):
            return []
        return payloads

    if not p.is_dir():
        return []

    payloads = []
    for dirpath, dirnames, filenames in os.walk(p):
        dirnames[:] = [d for d in dirnames if d != "__MACOSX"]
        for filename in filenames:
            if not is_image_file(filename):
                continue
            full = Path(dirpath) / filename
            try:
                payloads.append((full.relative_to(p).as_posix(), full.read_bytes()))
            except OSError:
                continue
    return payloads


def folder_content_fingerprint(item_path: str) -> Optional[str]:
    """
    SHA-256 of every image file, folded in relative-name order.
    Identical bytes match. A re-encoded page does not.
    Cached per path while file sizes and modification times are unchanged.
    """
    from src import image_cache

    token = image_cache.content_token(item_path)
    cached = image_cache.get(item_path, "sha256", token) if token else None
    if cached:
        return cached
    result = _compute_content_fingerprint(item_path)
    if result and token:
        image_cache.put(item_path, "sha256", token, result)
    return result


def _compute_content_fingerprint(item_path: str) -> Optional[str]:
    payloads = _image_payloads(item_path)
    if not payloads:
        return None
    folded = hashlib.sha256()
    for name, data in sorted(payloads, key=lambda item: item[0].lower()):
        digest = hashlib.sha256(data).hexdigest()
        folded.update(name.encode("utf-8"))
        folded.update(b"\0")
        folded.update(digest.encode("ascii"))
        folded.update(b"\n")
    return folded.hexdigest()
