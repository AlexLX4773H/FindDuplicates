"""File actions skip missing sources, handle nested paths, and archive into ARCHIVE_DIR."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.actions import ActionExecutor


def _make(root: Path, rel: str) -> Path:
    path = root / rel
    path.mkdir(parents=True, exist_ok=True)
    (path / "page01.jpg").write_bytes(b"x")
    return path


def test_missing_source_is_skipped_not_error():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        ex = ActionExecutor(str(tmp / "archive"))
        result = ex.execute_plan(
            [{"item_path": str(tmp / "lib" / "gone"), "action": "move_archive"}],
            dry_run=False,
        )
        assert result["errors"] == []
        assert result["skipped"] == 1
        assert result["skipped_items"][0]["reason"] == "source not found"


def test_parent_moved_first_and_child_skipped():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        parent = _make(tmp, "lib/Series 01 + 02")
        child = _make(parent, "Series Part")
        ex = ActionExecutor(str(tmp / "archive"))
        # Child listed first: the executor must still handle the parent first.
        result = ex.execute_plan(
            [
                {"item_path": str(child), "action": "move_archive"},
                {"item_path": str(parent), "action": "move_archive"},
            ],
            dry_run=False,
        )
        assert result["errors"] == []
        assert result["moved"] == 1
        assert result["skipped"] == 1
        assert "parent" in result["skipped_items"][0]["reason"]
        assert (tmp / "archive" / "lib" / "Series 01 + 02" / "Series Part" / "page01.jpg").exists()
        assert not parent.exists()


def test_archive_collision_gets_suffix():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        src = _make(tmp, "lib/Book")
        _make(tmp, "archive/lib/Book")
        ex = ActionExecutor(str(tmp / "archive"))
        result = ex.execute_plan([{"item_path": str(src), "action": "move_archive"}], dry_run=False)
        assert result["errors"] == []
        assert (tmp / "archive" / "lib" / "Book (2)" / "page01.jpg").exists()


def test_relative_archive_dir_resolves_under_archive_env():
    with tempfile.TemporaryDirectory() as tmp:
        old = os.environ.get("ARCHIVE_DIR")
        os.environ["ARCHIVE_DIR"] = str(Path(tmp) / "mounted")
        try:
            ex = ActionExecutor()
            root = Path(tmp).resolve() / "mounted"
            assert ex.resolve_archive_root("./archive") == root
            assert ex.resolve_archive_root("") == root
            assert ex.resolve_archive_root("batch1") == root / "batch1"
            absolute = Path(tmp).resolve() / "elsewhere"
            assert ex.resolve_archive_root(str(absolute)) == absolute
        finally:
            if old is None:
                os.environ.pop("ARCHIVE_DIR", None)
            else:
                os.environ["ARCHIVE_DIR"] = old


def test_dry_run_changes_nothing_and_logs():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        src = _make(tmp, "lib/Book")
        doomed = _make(tmp, "lib/Other")
        logs = []
        ex = ActionExecutor(str(tmp / "archive"))
        result = ex.execute_plan(
            [
                {"item_path": str(src), "action": "move_archive"},
                {"item_path": str(doomed), "action": "delete"},
            ],
            dry_run=True,
            log_fn=lambda msg, level: logs.append((level, msg)),
        )
        assert result["moved"] == 1 and result["deleted"] == 1
        assert src.exists() and doomed.exists()
        assert not (tmp / "archive").exists()
        assert any("simulated" in msg for _, msg in logs)
        assert logs[-1][0] == "SUCCESS"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"PASS {name}")
