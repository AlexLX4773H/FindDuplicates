"""
Safe File Operations & Archive Engine
Manages moving duplicates to archive directories or safely deleting redundant releases.
Includes dry-run validation, path containment verification, and detailed audit logging.
"""

import os
import shutil
from pathlib import Path
from typing import List, Dict, Any, Optional, Callable
from datetime import datetime
from src.models import ActionType

LogFn = Callable[[str, str], None]


def _noop_log(message: str, level: str = "INFO") -> None:
    pass


def _is_under(path: Path, ancestors: set) -> bool:
    """True when any parent of path is in ancestors."""
    return any(parent in ancestors for parent in path.parents)


class ActionExecutor:
    def __init__(self, default_archive_dir: Optional[str] = None):
        raw = default_archive_dir or os.getenv("ARCHIVE_DIR") or "./archive"
        self.default_archive_dir = Path(raw).resolve()
        self.audit_log: List[Dict[str, Any]] = []

    def resolve_archive_root(self, custom_archive_dir: Optional[str]) -> Path:
        """
        Empty or './archive' uses the configured archive root (ARCHIVE_DIR).
        Other relative paths live under that root, never under the process CWD,
        so a Docker container never archives into an unmounted folder.
        """
        raw = (custom_archive_dir or "").strip()
        if not raw or raw.rstrip("/\\") in (".", "./archive", ".\\archive", "archive"):
            return self.default_archive_dir
        candidate = Path(raw)
        if candidate.is_absolute():
            return candidate.resolve()
        return (self.default_archive_dir / candidate).resolve()

    @staticmethod
    def _unique_destination(dest_path: Path) -> Path:
        """Adds ' (2)', ' (3)', ... when the destination already exists."""
        if not dest_path.exists():
            return dest_path
        stem, suffix = dest_path.stem, dest_path.suffix
        if dest_path.is_dir():
            stem, suffix = dest_path.name, ""
        n = 2
        while True:
            candidate = dest_path.with_name(f"{stem} ({n}){suffix}")
            if not candidate.exists():
                return candidate
            n += 1

    def execute_plan(
        self,
        actions: List[Dict[str, Any]],
        dry_run: bool = True,
        custom_archive_dir: Optional[str] = None,
        log_fn: Optional[LogFn] = None,
    ) -> Dict[str, Any]:
        """
        Executes or simulates a list of file actions:
        [
            { "item_path": "...", "action": "keep" | "move_archive" | "delete", "reason": "..." }
        ]
        Missing sources are skipped, not errors. Parents are handled before
        their children; a child whose parent was moved or deleted is skipped.
        """
        log = log_fn or _noop_log
        archive_root = self.resolve_archive_root(custom_archive_dir)
        mode_label = "DRY RUN" if dry_run else "PHYSICAL RUN"
        results = {
            "timestamp": datetime.now().isoformat(),
            "dry_run": dry_run,
            "archive_root": str(archive_root),
            "total_actions": len(actions),
            "kept": 0,
            "moved": 0,
            "deleted": 0,
            "skipped": 0,
            "skipped_items": [],
            "errors": [],
            "action_log": []
        }

        def normalize(item: Dict[str, Any]) -> str:
            return str(item.get("action", "keep")).lower()

        def is_change(act: str) -> bool:
            return act in (ActionType.MOVE_ARCHIVE.value, "move_archive", ActionType.DELETE.value, "delete")

        changes = [a for a in actions if is_change(normalize(a))]
        moves = [a for a in changes if normalize(a) in (ActionType.MOVE_ARCHIVE.value, "move_archive")]
        log(f"File actions started ({mode_label}): {len(changes)} to move/delete, archive root: {archive_root}", "INFO")

        if moves and not dry_run:
            try:
                archive_root.mkdir(parents=True, exist_ok=True)
                probe = archive_root / f".write_test_{os.getpid()}"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink()
            except Exception as e:
                msg = f"Archive folder is not writable: {archive_root} ({e}). No files were changed."
                results["errors"].append(msg)
                log(msg, "ERROR")
                return results

        # Parents first, so a moved folder takes its children with it.
        ordered = sorted(actions, key=lambda a: len(Path(a.get("item_path", "")).parts))
        handled: set = set()

        def skip(src_path: Path, action_name: str, reason_text: str, prefix: str = "") -> None:
            results["skipped"] += 1
            results["skipped_items"].append({"source": str(src_path), "reason": reason_text})
            results["action_log"].append({
                "source": str(src_path),
                "action": action_name,
                "status": "skipped",
                "reason": reason_text
            })
            log(f"{prefix} [SKIP] {src_path} ({reason_text})".strip(), "WARN")

        done = 0
        for item in ordered:
            raw_path = item.get("item_path", "")
            action_str = normalize(item)
            reason = item.get("reason", "")
            src_path = Path(raw_path)

            if action_str in (ActionType.KEEP.value, "keep"):
                results["kept"] += 1
                results["action_log"].append({
                    "source": str(src_path),
                    "action": "KEEP",
                    "status": "retained",
                    "reason": reason
                })
                continue

            if action_str in (ActionType.SKIP.value, "skip"):
                results["skipped"] += 1
                continue

            is_move = action_str in (ActionType.MOVE_ARCHIVE.value, "move_archive")
            action_name = "MOVE_ARCHIVE" if is_move else "DELETE"
            done += 1
            prefix = f"({done}/{len(changes)})"

            if _is_under(src_path, handled):
                skip(src_path, action_name, "parent folder already moved/deleted", prefix)
                continue

            if not src_path.exists():
                skip(src_path, action_name, "source not found", prefix)
                continue

            if is_move:
                try:
                    dest_dir = archive_root / src_path.parent.name
                    dest_path = dest_dir / src_path.name
                    if not dry_run:
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        dest_path = self._unique_destination(dest_path)
                        log(f"{prefix} [MOVE] {src_path} -> {dest_path}", "INFO")
                        shutil.move(str(src_path), str(dest_path))
                    else:
                        log(f"{prefix} [MOVE simulated] {src_path} -> {dest_path}", "INFO")
                    handled.add(src_path)
                    results["moved"] += 1
                    results["action_log"].append({
                        "source": str(src_path),
                        "destination": str(dest_path),
                        "action": action_name,
                        "status": "simulated" if dry_run else "success",
                        "reason": reason
                    })
                except Exception as e:
                    msg = f"Failed moving {src_path}: {e}"
                    results["errors"].append(msg)
                    log(msg, "ERROR")
            else:
                try:
                    if not dry_run:
                        log(f"{prefix} [DELETE] {src_path}", "INFO")
                        if src_path.is_dir():
                            shutil.rmtree(str(src_path))
                        else:
                            src_path.unlink()
                    else:
                        log(f"{prefix} [DELETE simulated] {src_path}", "INFO")
                    handled.add(src_path)
                    results["deleted"] += 1
                    results["action_log"].append({
                        "source": str(src_path),
                        "action": action_name,
                        "status": "simulated" if dry_run else "success",
                        "reason": reason
                    })
                except Exception as e:
                    msg = f"Failed deleting {src_path}: {e}"
                    results["errors"].append(msg)
                    log(msg, "ERROR")

        summary = (
            f"File actions finished ({mode_label}): kept {results['kept']}, moved {results['moved']}, "
            f"deleted {results['deleted']}, skipped {results['skipped']}, errors {len(results['errors'])}"
        )
        log(summary, "ERROR" if results["errors"] else "SUCCESS")

        self.audit_log.extend(results["action_log"])
        return results
