"""Keep All and Pre-Select Best change only the report section that is open.

The page functions are taken from index.html and run in node against a small
report, so the test exercises the real button logic. Skipped without node.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

HTML = Path(__file__).resolve().parent.parent / "src" / "web" / "templates" / "index.html"
FUNCTIONS = [
    "sectionLabel",
    "currentSearchQuery",
    "visibleDuplicateGroups",
    "visiblePartials",
    "isWholeChapter",
    "keepAllDuplicates",
    "autoSelectRecommended",
    "updateReportActions",
]

HARNESS = r"""
let reportSubFilter = 'all';
let duplicatesData = [];
let partialsData = [];
let selectedActions = {};
let searchValue = '';
const elements = {};
function element(id) {
  if (!elements[id]) {
    const classes = new Set();
    elements[id] = {
      id, innerText: '', textContent: '', title: '', disabled: false, value: '',
      classList: {
        add: (...c) => c.forEach(x => classes.add(x)),
        remove: (...c) => c.forEach(x => classes.delete(x)),
        toggle: (c, on) => { const want = on === undefined ? !classes.has(c) : on; want ? classes.add(c) : classes.delete(c); return want; },
        contains: c => classes.has(c),
      },
    };
  }
  return elements[id];
}
const document = {
  getElementById: id => {
    if (id === 'searchInput') { const el = element(id); el.value = searchValue; return el; }
    return element(id);
  },
};
function alert() {}
function renderActiveView() {}
function updateActionBadge() {}
function closeFloatingMenus() {}

const REPORT_GROUPS = [
  { target_type: 'manga', title: 'Can I Touch Those, Mino', sub_title: 'Chapter 12', recommended_keep_path: '/m/keep',
    items: [{ raw_name: 'Ch.12 MangaDex', file_path: '/m/keep' }, { raw_name: 'Ch.12 copy', file_path: '/m/dupe' }] },
  { target_type: 'doujinshi', title: 'Souko no Tobari San', sub_title: 'Uncredited', recommended_keep_path: '/d/keep',
    items: [{ raw_name: 'Souko', file_path: '/d/keep' }, { raw_name: 'Souko rescan', file_path: '/d/dupe' }] },
  { target_type: 'video', title: 'Clip', sub_title: 'Near-duplicate video', recommended_keep_path: '/v/keep',
    items: [{ raw_name: 'clip 1080p', file_path: '/v/keep' }, { raw_name: 'clip 720p', file_path: '/v/dupe' }] },
];
const REPORT_PARTIALS = [
  { series_name: 'Siscon Ani', issue_type: 'fractional_overlap', description: 'Sub-chapter 5.1 coexists with consolidated Chapter 5.',
    affected_items: [{ raw_name: 'Chapter 5', file_path: '/p/whole', chapter_num: 5 }, { raw_name: 'Chapter 5.1', file_path: '/p/split', chapter_num: 5.1 }] },
  { series_name: 'Siscon Ani', issue_type: 'missing_chapters', description: 'Missing chapters: 3', affected_items: [] },
];
const ALL_PATHS = ['/m/keep', '/m/dupe', '/d/keep', '/d/dupe', '/v/keep', '/v/dupe', '/p/whole', '/p/split'];

function scenario(section, query, run) {
  reportSubFilter = section;
  searchValue = query;
  duplicatesData = JSON.parse(JSON.stringify(REPORT_GROUPS));
  partialsData = JSON.parse(JSON.stringify(REPORT_PARTIALS));
  selectedActions = {};
  ALL_PATHS.forEach(p => { selectedActions[p] = 'untouched'; });
  run();
  return selectedActions;
}

function labels(section) {
  reportSubFilter = section;
  updateReportActions();
  return {
    keep: element('btnKeepAll').innerText,
    keepDisabled: element('btnKeepAll').disabled,
    preselectDisabled: element('btnPreselect').disabled,
    archive: element('preselectArchiveOption').innerText,
    del: element('preselectDeleteOption').innerText,
  };
}

const results = {
  keepManga: scenario('manga', '', () => keepAllDuplicates()),
  keepPartials: scenario('partials', '', () => keepAllDuplicates()),
  keepAll: scenario('all', '', () => keepAllDuplicates()),
  keepAllSearch: scenario('all', 'souko', () => keepAllDuplicates()),
  keepMissing: scenario('missing', '', () => keepAllDuplicates()),
  archiveDoujinshi: scenario('doujinshi', '', () => autoSelectRecommended('move_archive')),
  deleteVideo: scenario('video', '', () => autoSelectRecommended('delete')),
  archivePartials: scenario('partials', '', () => autoSelectRecommended('move_archive')),
  archiveMissing: scenario('missing', '', () => autoSelectRecommended('move_archive')),
  labels: Object.fromEntries(['all', 'manga', 'doujinshi', 'video', 'partials', 'missing'].map(s => [s, labels(s)])),
};
console.log(JSON.stringify(results));
"""


def _function_source(html: str, name: str) -> str:
    match = re.search(r"\n    (?:async )?function " + re.escape(name) + r"\(.*?\n    \}\n", html, re.S)
    assert match, f"function {name} not found in index.html"
    return match.group(0)


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    html = HTML.read_text(encoding="utf-8")
    script = HARNESS.replace(
        "function alert() {}",
        "function alert() {}\n" + "\n".join(_function_source(html, name) for name in FUNCTIONS),
    )
    path = tmp_path_factory.mktemp("scoped") / "harness.js"
    path.write_text(script, encoding="utf-8")
    proc = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _changed(actions):
    return {path: action for path, action in actions.items() if action != "untouched"}


def test_keep_all_on_manga_leaves_other_sections(results):
    assert _changed(results["keepManga"]) == {"/m/keep": "keep", "/m/dupe": "keep"}


def test_keep_all_on_partials_changes_only_partials(results):
    assert _changed(results["keepPartials"]) == {"/p/whole": "keep", "/p/split": "keep"}


def test_keep_all_on_all_duplicates_skips_partials(results):
    assert _changed(results["keepAll"]) == {
        "/m/keep": "keep", "/m/dupe": "keep",
        "/d/keep": "keep", "/d/dupe": "keep",
        "/v/keep": "keep", "/v/dupe": "keep",
    }


def test_search_filter_narrows_the_scope(results):
    assert _changed(results["keepAllSearch"]) == {"/d/keep": "keep", "/d/dupe": "keep"}


def test_preselect_on_doujinshi_changes_only_doujinshi(results):
    assert _changed(results["archiveDoujinshi"]) == {"/d/keep": "keep", "/d/dupe": "move_archive"}


def test_preselect_delete_on_videos(results):
    assert _changed(results["deleteVideo"]) == {"/v/keep": "keep", "/v/dupe": "delete"}


def test_preselect_on_partials_keeps_whole_and_archives_splits(results):
    assert _changed(results["archivePartials"]) == {"/p/whole": "keep", "/p/split": "move_archive"}


def test_missing_chapters_changes_nothing(results):
    assert _changed(results["keepMissing"]) == {}
    assert _changed(results["archiveMissing"]) == {}


def test_toolbar_labels_follow_the_section(results):
    labels = results["labels"]
    assert labels["all"]["keep"] == "Keep All Duplicates"
    assert labels["manga"]["keep"] == "Keep All Manga"
    assert labels["doujinshi"]["keep"] == "Keep All Doujinshi"
    assert labels["video"]["keep"] == "Keep All Videos"
    assert labels["partials"]["keep"] == "Keep All Partials"
    assert labels["partials"]["archive"] == "Archive splits"
    assert labels["partials"]["del"] == "Delete splits"
    assert labels["manga"]["archive"] == "Archive duplicates"
    for section in ("all", "manga", "doujinshi", "video", "partials"):
        assert labels[section]["keepDisabled"] is False
        assert labels[section]["preselectDisabled"] is False
    assert labels["missing"]["keepDisabled"] is True
    assert labels["missing"]["preselectDisabled"] is True


def test_toolbar_updates_when_the_tab_changes():
    html = HTML.read_text(encoding="utf-8")
    body = _function_source(html, "updateSubfilterButtons")
    assert "updateReportActions()" in body
    for element_id in ("btnPreselect", "preselectArchiveOption", "preselectDeleteOption"):
        assert f'id="{element_id}"' in html
