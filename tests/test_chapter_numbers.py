"""Chapter numbers are read from manga/manhwa names that never say 'Chapter'."""
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.parser import parse_manga_chapter_name

SLIME = "Slime Taoshite 300 nen, Shiranai Uchi ni Level Max ni Nattemashita"
TEIHEN = "Teihen Boukensha dakedo Mahou wo Kiwamete Miru koto ni shita"


@pytest.mark.parametrize("name, series, expected", [
    # Bare number left after the scraper hash is stripped.
    ("34_6034d2", "Kenja no Mago SS", 34.0),
    ("10_15f54b", "Kenja no Mago SS", 10.0),
    ("2.1_7e66fa", "Save & Load no Dekiru Yadoya San", 2.1),
    ("10_15f54b.cbz", "Kenja no Mago SS", 10.0),
    # Leading number followed by a title or tag.
    ("1 Vol 01_6ed266", "Kanteishi", 1.0),
    ("16.2 Vol 01_951d94", "Kanteishi", 16.2),
    ("21 Hoo and Kuu_6b46d7", "Save & Load no Dekiru Yadoya San", 21.0),
    ("13.6 Omake_94f57d", "It's My Life", 13.6),
    ("37 Kouhai-chan, Part 11_8ebb69", "Getsuyoubi no Tawawa", 37.0),
    ("34.5 Volume 3 Omake 4_bb06d3", "Nukenai Seiken chan", 34.5),
    # Series title repeated in front of the number, even when the folder name is shortened.
    (f"{TEIHEN} 10.1_848047", TEIHEN, 10.1),
    ("Slime Taoshite 300-nen, Shiranai Uchi ni Level Max ni Nattemashita 35_22920c", SLIME, 35.0),
    ("Slime Taoshite 300-nen, Shiranai Uchi ni Level Max ni Nattemashita 11 The Dragons Great Dispute (part 1)_f8b93e", SLIME, 11.0),
    ("I've Got Bigger Boobs Than Your Girlfriend 11 My Classmate (2)_80f657", "Ive Got Bigger Boobs Than", 11.0),
    ("I've Got Bigger Boobs Than Your Girlfriend 16_8671ad", "Ive Got Bigger Boobs Than", 16.0),
    ("Ataerareta Skill wo Tsukatte Kasei de Isekai Bijotachi to Ichaicha shitai 1.1_21b703", "Ataerareta Skill wo Tsukatte", 1.1),
    # A number in the scanlator group name is not the chapter.
    ("77 Scans_Ch.5", "Series", 5.0),
])
def test_unlabeled_chapter_numbers(name, series, expected):
    assert parse_manga_chapter_name(name, series).chapter_num == expected


@pytest.mark.parametrize("name, expected", [
    # 'ch' / 'c' inside a word is not a chapter marker.
    ("Uploaded by andyarc1995_Ch.133.5 - Break Notice_669423", 133.5),
    ("18.2 Rosewood Academy Exhibition Match 1_d9ec3d", 18.2),
    # The leading number wins over a later mention of another chapter or a C90 event tag.
    ("13.5 Everyone, After Chapter 13_e764c4", 13.5),
    ("2.5 Getsuyoubi no Tawawa Sono II + _ C90 Kaijou Gentei_158b11", 2.5),
])
def test_misread_numbers_are_corrected(name, expected):
    assert parse_manga_chapter_name(name, "Series").chapter_num == expected


@pytest.mark.parametrize("name, series", [
    ("Prologue_fd82c9", "Eiyuu Kyoushitsu"),
    ("Vol.10 Afterword_67dc3a", "Hataraku Maou sama!"),
    ("Vol.10 Chapter X_ The Devil and the Hero Buy a Children's Futon (Part 1)_1b1894", "Hataraku Maou sama!"),
    ("Oneshot_ Young Jump Special 6_051f64", "Onepunch Man"),
    ("Chapter_6689fa", "Isekai Walking"),
])
def test_names_without_a_chapter_number_stay_unnumbered(name, series):
    assert parse_manga_chapter_name(name, series).chapter_num is None


@pytest.mark.parametrize("name, expected", [
    ("Chapter 10_48a245", 10.0),
    ("Chapter 20.1_3f306b", 20.1),
    ("Fuyuking_Ch.12 - Friendly Appeal MC vs Clumsy Kuudere_a807a8", 12.0),
    ("TeruTeruScans_Ch.12.5 - Twitter Extra - MC vs Loving Childhood Friend_51adb7", 12.5),
    ("Ch. 14_bf56de", 14.0),
    ("Vol. 2 Ch. 10", 10.0),
    ("Series c012", 12.0),
    ("Episode 7", 7.0),
    ("Title - 012", 12.0),
])
def test_labeled_chapter_numbers_unchanged(name, expected):
    assert parse_manga_chapter_name(name, "Series").chapter_num == expected


def test_tmp_copy_keeps_hash_and_number():
    item = parse_manga_chapter_name("158_102aef_tmp", "Isekai Walking")
    assert item.chapter_num == 158.0
    assert item.hash_id == "102aef"


def test_volume_is_still_read_next_to_a_leading_chapter():
    item = parse_manga_chapter_name("1 Vol 01_6ed266", "Kanteishi")
    assert (item.chapter_num, item.volume_num) == (1.0, 1.0)
