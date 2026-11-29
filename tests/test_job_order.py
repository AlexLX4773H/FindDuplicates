"""Scan job display order."""
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.web.jobs import ScanJobManager


@pytest.fixture()
def manager(tmp_path, monkeypatch):
    mgr = ScanJobManager(filename="jobs_order_test.json")
    monkeypatch.setattr(mgr, "_get_storage_path", lambda: tmp_path / "jobs_order_test.json")
    mgr._save_all([{"id": f"job_{c}", "name": c.upper()} for c in "abcd"])
    return mgr


def _ids(jobs):
    return [j["id"] for j in jobs]


def test_full_reorder_persists(manager):
    manager.reorder_jobs(["job_d", "job_c", "job_b", "job_a"])
    assert _ids(manager.list_jobs()) == ["job_d", "job_c", "job_b", "job_a"]


def test_partial_list_keeps_rest_in_order(manager):
    result = manager.reorder_jobs(["job_c"])
    assert _ids(result) == ["job_c", "job_a", "job_b", "job_d"]


def test_unknown_and_duplicate_ids_ignored(manager):
    result = manager.reorder_jobs(["job_x", "job_b", "job_b", "job_a"])
    assert _ids(result) == ["job_b", "job_a", "job_c", "job_d"]
    assert len(manager.list_jobs()) == 4
