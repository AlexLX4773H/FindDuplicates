"""Tree dump parsing formats and the upload/list/parse/delete API."""
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.parser import parse_tree_dump_lines

# `tree /a /f` output: folders with +---/\---, archive files listed without a marker.
ASCII_DUMP = "\r\n".join([
    "Folder PATH listing for volume Share",
    "Volume serial number is F22C-D994",
    "Z:.",
    "+---Manga_1",
    "|   \\---Ongoing",
    "|       \\---Some Series",
    "|           |   Chapter 1.cbz",
    "|           |   Chapter 1.1.cbz",
    "|           |   Chapter 1.2.cbz",
    "|           |   001.jpg",
    "|           \\---Chapter 2",
    "\\---Manga_2",
    "    \\---Done",
    "        \\---Other",
    "            +---Chapter 5",
    "            \\---Chapter 5.2",
    "",
])

EXPECTED = [
    "Manga_1/Ongoing/Some Series/Chapter 1.cbz",
    "Manga_1/Ongoing/Some Series/Chapter 1.1.cbz",
    "Manga_1/Ongoing/Some Series/Chapter 1.2.cbz",
    "Manga_1/Ongoing/Some Series/Chapter 2",
    "Manga_2/Done/Other/Chapter 5",
    "Manga_2/Done/Other/Chapter 5.2",
]


def _box(text: str) -> str:
    return (text.replace("+---", "├───")
                .replace("\\---", "└───")
                .replace("|", "│"))


def test_ascii_tree_with_files():
    kind, items = parse_tree_dump_lines(ASCII_DUMP.splitlines())
    assert kind == "manga"
    assert [i.file_path for i in items] == EXPECTED
    assert [i.chapter_num for i in items] == [1.0, 1.1, 1.2, 2.0, 5.0, 5.2]


def test_box_drawing_tree():
    kind, items = parse_tree_dump_lines(_box(ASCII_DUMP).splitlines())
    assert kind == "manga"
    assert [i.file_path for i in items] == EXPECTED


def test_tree_type_override():
    plain = ASCII_DUMP.replace("Manga_", "Vol_")
    auto_kind, _ = parse_tree_dump_lines(plain.splitlines())
    assert auto_kind == "doujinshi"
    forced_kind, items = parse_tree_dump_lines(plain.splitlines(), tree_type="manga")
    assert forced_kind == "manga"
    assert len(items) == 6


def test_decode_utf16_and_utf8():
    from src.web.app import decode_tree_dump
    text = _box(ASCII_DUMP)
    assert decode_tree_dump(b"\xff\xfe" + text.encode("utf-16-le")) == text
    assert decode_tree_dump(text.encode("utf-16-le")) == text
    assert decode_tree_dump(text.encode("utf-8")) == text
    assert decode_tree_dump(b"\xef\xbb\xbf" + text.encode("utf-8")) == text
    assert decode_tree_dump(ASCII_DUMP.encode("cp437")) == ASCII_DUMP


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from src.web import app as app_module

    dump_dir = tmp_path / "tree_dumps"
    dump_dir.mkdir()
    monkeypatch.setattr(app_module, "_tree_dump_dir", lambda: dump_dir)
    monkeypatch.setattr(app_module, "record_run_history", lambda **kwargs: None)
    monkeypatch.setitem(app_module.STATE, "is_scanning", False)
    return TestClient(app_module.app), dump_dir


def test_upload_list_parse_delete(client):
    http, dump_dir = client
    payload = b"\xff\xfe" + _box(ASCII_DUMP).encode("utf-16-le")
    res = http.post("/api/tree-dumps", files={"file": ("../../evil name.txt", payload, "text/plain")})
    assert res.status_code == 200, res.text
    dump = res.json()["dump"]
    assert dump["filename"] == "evil name.txt"
    assert dump["detected_type"] == "manga"
    assert dump["line_count"] == len(ASCII_DUMP.splitlines())
    assert (dump_dir / "evil name.txt").read_text(encoding="utf-8").startswith("Folder PATH")

    again = http.post("/api/tree-dumps", files={"file": ("evil name.txt", payload, "text/plain")})
    assert again.json()["dump"]["filename"] == "evil name (2).txt"

    listed = http.get("/api/tree-dumps").json()["dumps"]
    assert {d["filename"] for d in listed} == {"evil name.txt", "evil name (2).txt"}

    parsed = http.post("/api/tree-dumps/evil name.txt/parse", json={"tree_type": "auto"})
    assert parsed.status_code == 200, parsed.text
    body = parsed.json()
    assert body["type"] == "manga" and body["scanned"] == 6

    partials = http.get("/api/partials").json()
    splits = {p["series_name"]: p for p in partials if p["issue_type"] == "fractional_overlap"}
    assert set(splits) == {"Some Series", "Other"}
    assert "1.1, 1.2" in splits["Some Series"]["description"]
    assert len(splits["Some Series"]["affected_items"]) == 3

    assert http.delete("/api/tree-dumps/evil name.txt").status_code == 200
    assert not (dump_dir / "evil name.txt").exists()
    assert not (dump_dir / "evil name.txt.meta.json").exists()


def test_rejects_bad_uploads_and_traversal(client):
    http, _ = client
    res = http.post("/api/tree-dumps", files={"file": ("notes.txt", b"just some text\n", "text/plain")})
    assert res.status_code == 400
    assert http.post("/api/tree-dumps", files={"file": ("empty.txt", b"   ", "text/plain")}).status_code == 400
    assert http.delete("/api/tree-dumps/..%2F..%2Fscan_jobs.json").status_code == 404
    assert http.post("/api/tree-dumps/missing.txt/parse", json={}).status_code == 404
