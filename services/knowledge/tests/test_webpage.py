"""网页文字不能悄悄丢失。页面结构取自学校网站的真实网页。"""

import asyncio
import random

from knowledge.chunking import LIMIT, Chunk, split_document
from knowledge.pipeline import Pipeline, file_version
from knowledge.webpage import SHORT, decode, full_text, missing, restore, unwrap_forms
from test_knowledge import FakeEmbedder, finish, memory_store

PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>副卡</title>
<style>p{color:red}</style></head><body>
<nav><p>首页导航不需要入库</p></nav><ul><li><a href="/">相关链接列表不需要入库</a></li></ul>
<p>原文地址：<a href="https://a.cn/1.htm">https://a.cn/1.htm</a></p>
<form name="_newscontent" onsubmit="return a > b">
<h1>教工副卡办理</h1><script>var hidden = "脚本不需要入库";</script>
<p>教职工可为家属办理<strong>一张</strong>副卡。</p><h2>地点</h2>
<table><tr><td><p>服务点</p></td><td>4-508</td></tr></table>
<div>线上申请后到<a href="/4-508.htm">服务点</a>办理。
</form></body></html>"""


def stored(chunks):
    return "\n".join("\n".join([*c.headings, c.text]) for c in chunks)


def test_form_tags_are_removed_but_their_content_stays():
    cleaned = unwrap_forms(PAGE.encode()).decode()
    assert "<form" not in cleaned and "</form" not in cleaned and "a > b" not in cleaned
    assert "<h1>教工副卡办理</h1>" in cleaned and "4-508" in cleaned
    assert unwrap_forms(b"<formula>x</formula><FORM>y</FORM >") == b"<formula>x</formula>\ny\n"


def test_full_text_keeps_headings_and_table_rows():
    [first, second] = split_document(full_text(PAGE.encode()))
    assert first.headings == ("教工副卡办理",) and "家属办理一张副卡" in first.text
    assert second.headings == ("教工副卡办理", "地点")
    assert second.text == "服务点 | 4-508\n\n线上申请后到服务点办理。"
    assert "脚本" not in stored([first, second])


def test_page_whose_body_was_dropped_is_restored_in_order():
    shell = [Chunk("原文地址：[https://a.cn/1.htm](https://a.cn/1.htm)", 1, 1, ())]
    for chunks in (shell, []):
        text = stored(restore(PAGE.encode(), chunks))
        assert text.index("家属办理") < text.index("4-508") < text.index("线上申请")


def test_complete_page_is_left_alone_even_with_links_and_markup():
    chunks = [
        Chunk(
            "原文地址：[https://a.cn/1.htm](https://a.cn/1.htm)\n\n教职工可为家属办理**一张**副卡。"
            "\n\n<table><tr><td><p>服务点</p></td><td>4-508</td></tr></table>"
            "\n\n线上申请后到[服务点](/4-508.htm)办理。",
            1,
            1,
            ("教工副卡办理", "地点"),
        )
    ]
    assert missing(PAGE.encode(), chunks)[0] == []
    assert restore(PAGE.encode(), chunks) is chunks


def test_any_dropped_lines_come_back():
    """随机丢掉一部分段落，补回后每一段都要在。"""
    draw = random.Random(0)
    for _ in range(200):
        lines = [
            f"第{i}号事项" + "".join(chr(draw.randint(0x4E00, 0x9FA5)) for _ in range(size))
            for i, size in enumerate(draw.choices([2, 30, 300, 1500], k=draw.randint(1, 12)))
        ]
        html = "<body>" + "".join(f"<div><p>{line}</p></div>" for line in lines) + "</body>"
        kept = [{"type": "text", "content": line} for line in lines if draw.random() < 0.7]
        chunks = restore(
            html.encode(), split_document({"pages": [{"page_idx": 0, "blocks": kept}]})
        )
        text = "".join(stored(chunks).split())
        for line in lines:
            assert line[:6] in text and line[-6:] in text
        assert missing(html.encode(), chunks)[0] == []
        assert all(len(c.text) <= LIMIT for c in chunks)


def test_small_leftovers_join_the_last_chunk():
    body = "补卡须携带本人有效证件到服务点办理。" * 5
    html = f"<p>{body}</p><p>审核：张三</p>".encode()
    [chunk] = restore(html, [Chunk(body, 1, 1, ("补卡",))])
    assert chunk.headings == ("补卡",) and chunk.text == f"{body}\n\n审核：张三"
    assert len("审核：张三") < SHORT


def test_encodings_and_unclosed_tags():
    for encoding in ("utf-8", "utf-8-sig", "gbk", "utf-16"):
        assert "借阅规定" in decode("<p>借阅规定</p>".encode(encoding))
    wrong = '<meta charset="gb2312"><p>借阅规定</p>'.encode()
    assert "借阅规定" in decode(wrong)
    [chunk] = split_document(full_text("<div><p>第一段<p>第二段<td>单元格".encode()))
    assert chunk.text == "第一段\n\n第二段\n\n单元格".replace("\n\n单元格", " | 单元格")


def test_ingest_restores_text_and_new_rules_reprocess_old_files(tmp_path, monkeypatch):
    path = tmp_path / "副卡.html"
    path.write_text(PAGE, encoding="utf-8")
    parsed = []

    async def parse(target):
        parsed.append(target.name)
        return {"pages": [{"page_idx": 0, "blocks": [{"type": "text", "content": "原文地址"}]}]}

    async def exercise():
        store = memory_store()
        pipeline = Pipeline(tmp_path, store=store, embedder=FakeEmbedder(), parse=parse)
        for _ in range(2):
            job = pipeline.submit("副卡.html")
            await finish(pipeline, job)
            assert job.status == "done"
        assert len(parsed) == 1
        hits = await store.search([1, 0, 0, 0], limit=20)
        assert "4-508" in "".join(hit["text"] for hit in hits)

        before = file_version(path)
        monkeypatch.setattr("knowledge.pipeline.REVISION", 99)
        assert file_version(path) != before
        await finish(pipeline, pipeline.submit("副卡.html"))
        assert len(parsed) == 2

    asyncio.run(exercise())


def test_identical_passages_are_returned_once():
    async def exercise():
        store = memory_store()
        await store.prepare(4)
        for name in ("a.htm", "a_标题.html"):
            chunks = [Chunk("补卡 20 元", 1, 1, ()), Chunk(f"来自 {name}", 1, 1, ())]
            await store.replace(name, "v", chunks, [[1, 0, 0, 0], [0.9, 0.1, 0, 0]])
        hits = await store.search([1, 0, 0, 0], limit=3)
        assert [h["text"] for h in hits].count("补卡 20 元") == 1 and len(hits) == 3

    asyncio.run(exercise())
