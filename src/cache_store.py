"""
On-disk cache used by expensive scans.
Video fingerprints live under cache/video_fingerprints/.
Image and archive hashes live in cache/image_hashes.sqlite (see src/image_cache.py).
Clearing removes files inside the cache directory and leaves reports and jobs alone.
"""

import os
import shutil
from pathlib import Path
from typing import Any, Dict, Optional

from src.config import load_config


def resolve_cache_directory(cfg: Optional[Dict[str, Any]] = None) -> Path:
    """Absolute cache root from config, defaulting to ./cache."""
    if cfg is None:
        cfg = load_config()
    raw = (cfg.get("image_inspection") or {}).get("cache_directory") or "./cache"
    return Path(raw).resolve()


def video_fingerprint_dir(cache_dir: Optional[Path] = None) -> Path:
    root = cache_dir if cache_dir is not None else resolve_cache_directory()
    return Path(root) / "video_fingerprints"


def _tree_stats(root: Path) -> Dict[str, int]:
    file_count = 0
    size_bytes = 0
    if root.exists():
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                file_count += 1
                try:
                    size_bytes += (Path(dirpath) / name).stat().st_size
                except OSError:
                    continue
    return {"file_count": file_count, "size_bytes": size_bytes}


def cache_summary(cache_dir: Optional[Path] = None) -> Dict[str, Any]:
    """File count and byte size of the whole cache directory and of each section."""
    from src import image_cache

    root = Path(cache_dir) if cache_dir is not None else resolve_cache_directory()
    totals = _tree_stats(root)
    video_dir = video_fingerprint_dir(root)
    video = {"path": str(video_dir), "exists": video_dir.exists(), **_tree_stats(video_dir)}
    image = image_cache.summary(root)
    return {
        "path": str(root),
        "exists": root.exists(),
        "file_count": totals["file_count"],
        "size_bytes": totals["size_bytes"],
        "sections": {"image": image, "video": video},
    }


def _remove_path(target: Path) -> Dict[str, int]:
    """Delete a file or folder and report what it held."""
    stats = {"file_count": 0, "size_bytes": 0}
    try:
        if target.is_file() or target.is_symlink():
            stats["size_bytes"] = target.stat().st_size
            stats["file_count"] = 1
            target.unlink()
        elif target.is_dir():
            stats = _tree_stats(target)
            shutil.rmtree(target, ignore_errors=True)
    except OSError:
        pass
    return stats


CACHE_KINDS = ("all", "image", "video")


def clear_cache(cache_dir: Optional[Path] = None, kind: str = "all") -> Dict[str, Any]:
    """
    Delete cached data inside the cache directory.
    kind: "all" (everything), "image" (image/archive hash database), or "video" (frame fingerprints).
    The cache directory itself is kept. Paths outside it are never touched.
    """
    from src import image_cache

    kind = (kind or "all").strip().lower()
    if kind not in CACHE_KINDS:
        raise ValueError(f"Unknown cache kind: {kind}")
    root = Path(cache_dir) if cache_dir is not None else resolve_cache_directory()
    root = root.resolve()
    deleted_files = 0
    freed_bytes = 0

    targets = []
    if root.exists():
        if kind == "all":
            targets = list(root.iterdir())
        elif kind == "image":
            targets = list(root.glob(image_cache.IMAGE_CACHE_FILENAME + "*"))
        else:
            targets = [video_fingerprint_dir(root)]

    if kind in ("all", "image"):
        image_cache.close()

    for child in targets:
        if not child.exists():
            continue
        stats = _remove_path(child)
        deleted_files += stats["file_count"]
        freed_bytes += stats["size_bytes"]

    root.mkdir(parents=True, exist_ok=True)
    summary = cache_summary(root)
    summary["kind"] = kind
    summary["deleted_files"] = deleted_files
    summary["freed_bytes"] = freed_bytes
    return summary
