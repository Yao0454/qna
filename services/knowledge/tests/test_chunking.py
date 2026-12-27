import random

from knowledge.chunking import LIMIT, OVERLAP, split_document


def page(index, *blocks):
    return {"page_idx": index, "blocks": [dict(b) for b in blocks]}


def title(text, level):
    return {"type": "paragraph_title", "level": level, "content": text}


def text(content, kind="text"):
    return {"type": kind, "content": content}


def test_headings_pages_and_furniture():
    chunks = split_document(
        {
            "pages": [
                page(
                    0,
                    text("公司机密", "header"),
                    title("手册", 1),
                    title("第一章 休假", 2),
                    text("年假十天。"),
                ),
                page(
                    1,
                    text("病假五天。"),
                    text("2", "page_number"),
                    title("报销", 2),
                    text("三十天内提交。"),
                ),
            ]
        }
    )
    assert [(c.headings, c.text, c.page_start, c.page_end) for c in chunks] == [
        (("手册", "第一章 休假"), "年假十天。\n\n病假五天。", 1, 2),
        (("手册", "报销"), "三十天内提交。", 2, 2),
    ]


def test_long_paragraph_splits_on_sentences_with_overlap():
    sentences = [f"第{i}条规定员工应当按时完成工作。" for i in range(200)]
    chunks = split_document({"pages": [page(0, text("".join(sentences)))]})
    assert len(chunks) > 2
    assert all(len(c.text) <= LIMIT for c in chunks)
    for sentence in sentences:
        assert any(sentence in c.text for c in chunks)
    first_of_second = chunks[1].text.split("。")[0] + "。"
    assert first_of_second in chunks[0].text and len(first_of_second) <= OVERLAP


def test_text_without_punctuation_never_exceeds_limit():
    chunks = split_document({"pages": [page(0, text("字" * 5000))]})
    assert all(len(c.text) <= LIMIT for c in chunks)
    assert sum(c.text.count("字") for c in chunks) >= 5000


def test_long_tables_repeat_their_header():
    markdown = "| 编号 | 名称 |\n| --- | --- |\n" + "".join(
        f"| {i} | 第{i}号设备的名称 |\n" for i in range(200)
    )
    html = (
        "<table><tr><th>编号</th></tr>"
        + "".join(f"<tr><td>第{i}行</td></tr>" for i in range(200))
        + "</table>"
    )
    for content, header, rows in (
        (markdown, "| 编号 | 名称 |", [f"| {i} | 第{i}号设备" for i in range(200)]),
        (html, "<th>编号</th>", [f"<td>第{i}行</td>" for i in range(200)]),
    ):
        chunks = split_document({"pages": [page(0, text(content, "table"))]})
        assert len(chunks) > 1
        assert all(header in c.text and len(c.text) <= LIMIT for c in chunks)
        assert all(sum(row in c.text for c in chunks) == 1 for row in rows)


def test_image_keeps_caption_only_and_title_only_document_is_searchable():
    image = {
        "type": "image",
        "content": "![](images/a.png)",
        "captions": [{"content": "图 1 组织结构"}],
        "footnotes": [],
    }
    assert [c.text for c in split_document({"pages": [page(0, image)]})] == ["图 1 组织结构"]
    assert [c.text for c in split_document({"pages": [page(0, title("封面", 1))]})] == ["封面"]
    assert split_document({"pages": [page(0)]}) == []


def test_content_broken_by_a_page_is_reconnected():
    """块的形状取自 MinerU 4.5.3 对真实 PDF 的返回。"""
    header = "| 编号 | 周期 |\n| --- | --- |\n"
    pages = [
        page(
            0,
            title("第 三 章 保 养", 2),
            text(header + "| A1 | 8天 |", "table"),
            text("1/3", "page_number"),
        ),
        page(
            1,
            {**text("| A2 | 9天 |\n| --- | --- |\n| A3 | 7天 |", "table"), "continues_prev": True},
        ),
        page(
            2,
            {**text("| A4 | 6天 |\n| --- | --- |", "table"), "continues_prev": True},
            text("负责人须在"),
        ),
        page(3, {**text("三天内签字。"), "continues_prev": True}),
    ]
    [chunk] = split_document({"pages": pages})
    assert chunk.headings == ("第三章保养",) and (chunk.page_start, chunk.page_end) == (1, 4)
    assert chunk.text == "\n\n".join(
        [
            header + "| A1 | 8天 |",
            header + "| A2 | 9天 |\n| A3 | 7天 |",
            header + "| A4 | 6天 |",
            "负责人须在三天内签字。",
        ]
    )


def test_html_table_continuation_gets_the_previous_header():
    first = "<table><tr><th>编号</th></tr><tr><td>A1</td></tr></table>"
    rest = {**text("<table><tr><td>A2</td></tr></table>", "table"), "continues_prev": True}
    [chunk] = split_document({"pages": [page(0, text(first, "table")), page(1, rest)]})
    assert "<table><tr><th>编号</th></tr><tr><td>A2</td></tr></table>" in chunk.text


def test_titles_without_body_are_never_lost():
    """MinerU 把条文认成标题时，连续几条之间没有正文，以前只剩最后一条。"""
    chunks = split_document(
        {
            "pages": [
                page(
                    0,
                    title("目录管理办法", 1),
                    title("第三章 目录编制", 2),
                    title("第八条 数据目录按照统一标准编制。", 2),
                    title("第九条 数据目录采用分层分类体系，", 2),
                    title("第十条 纳入目录的资源应填写元数据，主要包括：", 2),
                    text("（一）标识信息；"),
                    title("第四章 维护", 2),
                ),
                page(1, title("第五章 监督", 2), title("附件", 1), title("一、说明", 2)),
            ]
        }
    )
    assert [(c.headings, c.text, c.page_start) for c in chunks] == [
        (
            ("目录管理办法", "第三章 目录编制"),
            "第八条 数据目录按照统一标准编制。\n\n第九条 数据目录采用分层分类体系，\n\n"
            "第十条 纳入目录的资源应填写元数据，主要包括：\n\n（一）标识信息；",
            1,
        ),
        (("目录管理办法",), "第四章 维护", 1),
        (("目录管理办法",), "第五章 监督", 2),
        ((), "附件\n一、说明", 2),
    ]


def test_every_block_survives_any_order_of_titles():
    """随机排列标题和正文，任何一段都不能丢。"""
    draw = random.Random(0)
    for _ in range(300):
        blocks = [
            title(f"标题{i}号", draw.randint(1, 4))
            if draw.random() < 0.6
            else text(f"正文{i}号" + "字" * draw.choice([0, 100, 700, 1500]))
            for i in range(draw.randint(1, 12))
        ]
        chunks = split_document({"pages": [page(0, *blocks)]})
        stored = "\n".join("\n".join([*c.headings, c.text]) for c in chunks)
        assert all(f"{i}号" in stored for i in range(len(blocks)))
        assert all(len(c.text) <= LIMIT for c in chunks)


def test_short_opening_joins_the_first_section():
    chunks = split_document(
        {"pages": [page(0, text("原文地址：a.cn"), title("补卡", 1), text("费用" + "字" * 790))]}
    )
    assert [(c.headings, c.text[:12]) for c in chunks] == [(("补卡",), "原文地址：a.cn\n\n费")]
