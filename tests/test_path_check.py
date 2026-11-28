"""Job path check reports target and reference directories the server cannot see."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.web.app import PathCheckPayload, check_paths


def test_only_missing_directories_are_reported():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        target = root / "target"
        reference = root / "reference"
        target.mkdir()
        reference.mkdir()
        missing_target = str(root / "not_mounted_target")
        missing_reference = str(root / "not_mounted" / "Backup2")

        result = check_paths(
            PathCheckPayload(
                paths=[str(target), missing_target, "  "],
                reference_paths=[str(reference), missing_reference],
            )
        )

        assert result["missing_paths"] == [missing_target]
        assert result["missing_reference_paths"] == [missing_reference]


def test_file_is_not_a_directory():
    with tempfile.TemporaryDirectory() as tmp:
        file_path = Path(tmp) / "page.jpg"
        file_path.write_bytes(b"x")
        result = check_paths(PathCheckPayload(paths=[str(file_path)]))
        assert result["missing_paths"] == [str(file_path)]
        assert result["missing_reference_paths"] == []
