"""Scan job storage must never expose a half-written file to readers."""
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.web.jobs import ScanJobManager, JobStoreError


JOB_IDS = [f"job_{i}" for i in range(40)]


@pytest.fixture()
def manager(tmp_path, monkeypatch):
    mgr = ScanJobManager(filename="jobs_concurrency_test.json")
    monkeypatch.setattr(mgr, "_get_storage_path", lambda: tmp_path / "jobs_concurrency_test.json")
    mgr._save_all([
        {"id": job_id, "name": job_id.upper(), "description": "x" * 2000, "last_status": "never_run"}
        for job_id in JOB_IDS
    ])
    return mgr


def test_reads_during_status_updates_always_see_every_job(manager):
    stop = threading.Event()
    bad_reads = []

    def writer():
        while not stop.is_set():
            manager.update_job_run_status("job_0", status="running")
            time.sleep(0.001)  # let readers in between writes

    def reader():
        for _ in range(100):
            try:
                ids = [j.get("id") for j in manager.list_jobs()]
            except Exception as e:  # a failed read is also a bug here
                bad_reads.append(repr(e))
                continue
            if ids != JOB_IDS:
                bad_reads.append(ids)

    w = threading.Thread(target=writer)
    readers = [threading.Thread(target=reader) for _ in range(4)]
    w.start()
    for r in readers:
        r.start()
    for r in readers:
        r.join()
    stop.set()
    w.join()

    assert bad_reads == []


def test_corrupt_store_raises_and_is_not_overwritten(manager, tmp_path):
    path = tmp_path / "jobs_concurrency_test.json"
    path.write_text("{ not valid json", encoding="utf-8")

    with pytest.raises(JobStoreError):
        manager.list_jobs()
    with pytest.raises(JobStoreError):
        manager.update_job_run_status("job_0", status="running")

    assert path.read_text(encoding="utf-8") == "{ not valid json"


def test_save_leaves_no_temp_files(manager, tmp_path):
    manager.update_job_run_status("job_1", status="completed", duplicates_count=2)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["jobs_concurrency_test.json"]
