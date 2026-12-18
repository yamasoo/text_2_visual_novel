"""角色關係帶進標註提示詞：讀檔、挑列、分塊、沒有資料時照舊。"""
import dataclasses
import json

import pytest

from t2vn.annotate import ChapterContext, build_messages, relation_lines
from t2vn.chunked import ChunkStore, annotate_chunked
from t2vn.errors import SourceError
from t2vn.source_reader import Relation, read_relations

HEAD = "---\ntype: relations\n---\n\n# 角色關係\n\n> 說明\n\n"
ZH = "| 編號 | 誰 | 對誰 | 關係 | 態度 | 起始章 | 結束章 | 變化原因 |\n|---|---|---|---|---|---|---|---|\n"
CAST = {"characters": {
    "ellie_reed": {"names": {"zh-TW": "艾莉・里德"}, "aliases": [], "role": "protagonist"},
    "lao_zhang": {"names": {"zh-TW": "老張"}, "aliases": ["周伯"], "role": "supporting"},
    "gray": {"names": {"zh-TW": "灰鷹"}, "aliases": [], "role": "antagonist"}}}


def chapter(text="艾莉看著周伯。", number=5):
    return {"chapter_id": f"ch{number:03d}", "chapter_no": number, "title": "t", "paragraphs": [{"para_no": 1, "text": text}]}


def rel(who="艾莉・里德", toward="老張", start=1, end=None, attitude="信任"):
    return Relation(who, toward, "師徒", attitude, start, end)


def book(tmp_path, table, name="tracking/relations.md"):
    (tmp_path / "book.json").write_text("{}", encoding="utf-8")
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HEAD + table, encoding="utf-8")
    return tmp_path


def test_reads_all_three_languages(tmp_path):
    rows = read_relations(book(tmp_path, ZH + "| L001 | 艾莉・里德 | 老張 | 師徒 | 信任 | 第3章 | | |\n| L002 | 老張 | 艾莉・里德 | 師徒 | 戒備 | 1 | 0012 | 吵架 |\n"))
    assert rows == [rel(start=3), Relation("老張", "艾莉・里德", "師徒", "戒備", 1, 12)]
    en = "| ID | Who | Toward | Relationship | Attitude | From chapter | Until chapter | Why it changed |\n|---|---|---|---|---|---|---|---|\n| L1 | A | B | friends | warm | 1 | | |\n"
    assert read_relations(book(tmp_path, en))[0].attitude == "warm"
    ja = "| 番号 | 誰が | 誰に | 関係 | 態度 | 開始章 | 終了章 | 変化の理由 |\n|---|---|---|---|---|---|---|---|\n| L1 | A | B | 友人 | 親しい | 1 | | |\n"
    assert read_relations(book(tmp_path, ja))[0].toward == "B"


def test_missing_or_empty_is_fine_but_unknown_header_is_reported(tmp_path):
    assert read_relations(tmp_path) == []
    assert read_relations(book(tmp_path, ZH)) == []
    with pytest.raises(SourceError, match="unmapped relation column"):
        read_relations(book(tmp_path, "| 甲 | 乙 |\n|---|---|\n"))


def test_only_current_relations_between_people_in_the_chapter():
    rows = [rel(), rel(attitude="過去", end=4), rel(attitude="未來", start=6), rel(toward="灰鷹"), rel(who="沒建檔的人"),
            rel("周伯", "艾莉・里德", attitude="轉為戒備", end=5), rel("老張", "艾莉・里德", attitude="敵視", start=5)]
    lines = relation_lines(ChapterContext(chapter(), CAST, relations=rows))
    assert lines == ["- ellie_reed → lao_zhang：師徒，信任", "- lao_zhang → ellie_reed：師徒，轉為戒備（本章才改變，之前是這樣）",
                     "- lao_zhang → ellie_reed：師徒，敵視（從本章開始）"]


def test_prompt_is_unchanged_without_relations():
    plain = build_messages(ChapterContext(chapter(), CAST))[1]["content"]
    assert "角色關係" not in plain
    with_rel = build_messages(ChapterContext(chapter(), CAST, relations=[rel()]))[1]["content"]
    assert "師徒，信任" in with_rel and with_rel.replace(with_rel[with_rel.index("# 角色關係"):with_rel.index("# 已用過的 id")], "") == plain


def test_chunks_keep_relations_and_part(tmp_path, monkeypatch):
    seen = []

    def stop(ctx, *args, **kwargs):
        seen.append(ctx)
        raise RuntimeError("stop")

    monkeypatch.setattr("t2vn.chunked.annotate_chapter", stop)
    doc = chapter()
    doc["paragraphs"].append({"para_no": 2, "text": "老張點頭。"})
    ctx = ChapterContext(doc, CAST, relations=[rel()])
    with pytest.raises(RuntimeError):
        annotate_chunked(ctx, None, "b", "zh-TW", [[p] for p in doc["paragraphs"]], ChunkStore(tmp_path, lambda p: p))
    assert seen[0].relations == [rel()] and seen[0].part["total"] == 2
    assert dataclasses.replace(ctx, relations=[]).part is None


def test_studio_reads_library_and_survives_bad_table(tmp_path):
    from types import SimpleNamespace

    from t2vn.studio import Studio
    library = tmp_path / "lib"
    library.mkdir()
    book(library, ZH + "| L1 | 艾莉・里德 | 老張 | 師徒 | 信任 | 1 | | |\n")
    fake = SimpleNamespace(library_dir=lambda book_id: library)
    assert Studio.relations(fake, "b") == ([rel()], "")
    book(library, "| 甲 |\n|---|\n")
    rows, why = Studio.relations(fake, "b")
    assert rows == [] and "unmapped" in why
    assert Studio.relations(SimpleNamespace(library_dir=lambda book_id: None), "b") == ([], "")
    assert json.dumps(why)
