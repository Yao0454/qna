"""用内存版 Qdrant 跑真实的写入和检索，只替换向量模型和 MinerU。"""

import asyncio
import io
import json
import re
import zipfile

import httpx
import pytest
from knowledge import config, ingest_server, search_server
from knowledge.chunking import Chunk
from knowledge.embedding import BATCH, Embedder
from knowledge.mineru import ParseError, normalize_html, parse_file
from knowledge.names import match_name
from knowledge.pipeline import FileRejected, Pipeline
from knowledge.store import KnowledgeStore
from qdrant_client import AsyncQdrantClient

TOPICS = ("年假", "报销", "设备")


class FakeEmbedder:
    """按关键词出现次数生成向量，让相关性可以预期。"""

    async def documents(self, texts):
        return [[float(text.count(topic)) for topic in TOPICS] + [0.01] for text in texts]

    async def query(self, text):
        return (await self.documents([text]))[0]


def structured(*sections):
    blocks = []
    for heading, body in sections:
        blocks.append({"type": "paragraph_title", "level": 1, "content": heading})
        blocks.append({"type": "text", "content": body})
    return {"pages": [{"page_idx": 0, "blocks": blocks}]}


HANDBOOK = structured(("休假", "年假十天。"), ("费用", "报销须在三十天内提交。"))


def memory_store():
    return KnowledgeStore(AsyncQdrantClient(":memory:"))


async def call(server, name, **arguments):
    return (await server.call_tool(name, arguments))[1]


async def finish(pipeline, job):
    if task := pipeline.tasks.get(job.job_id):
        await task
    return job


def test_ingest_then_search_through_both_servers(tmp_path):
    (tmp_path / "手册.pdf").write_bytes(b"pdf")
    (tmp_path / "~$手册.docx").write_bytes(b"lock")
    (tmp_path / "说明.txt").write_bytes(b"txt")

    async def parse(path):
        return HANDBOOK

    async def exercise():
        store = memory_store()
        pipeline = Pipeline(tmp_path, store=store, embedder=FakeEmbedder(), parse=parse)
        ingest = ingest_server.create_server(pipeline)
        search = search_server.create_server(store, FakeEmbedder())

        empty = await call(search, "search_knowledge", query="年假")
        assert empty["data"]["passages"] == [] and "error" not in empty
        listed = await call(ingest, "list_source_files")
        assert listed["data"]["files"] == [{"file_name": "手册.pdf", "indexed": False}]

        assert (await call(ingest, "get_ingest_status"))["error"]["code"] == "NO_JOBS"
        started = await call(ingest, "ingest_documents", file_names=["手册.pdf", "无.pdf"])
        assert (started["data"]["submitted"], started["data"]["rejected"]) == (1, 1)
        await finish(pipeline, pipeline.latest_jobs()[0])
        status = (await call(ingest, "get_ingest_status"))["data"]
        assert (status["done"], status["processing"], status["files"][0]["chunks"]) == (1, 0, 2)
        assert (await call(ingest, "list_source_files"))["data"]["files"][0]["indexed"] is True

        found = await call(search, "search_knowledge", query="怎么报销", top_k=1)
        # *   要得再少也会多给几段，费用、地点这类信息才不会漏。
        passage, _ = found["data"]["passages"]
        assert passage["text"] == "报销须在三十天内提交。"
        assert (passage["file_name"], passage["page"], passage["section"]) == (
            "手册.pdf",
            1,
            "费用",
        )
        assert found["source"]["tool"] == "search_knowledge" and len(found["source"]["ref_id"]) == 8
        both = (await call(search, "search_knowledge", query="报销"))["data"]["passages"]
        assert len({item["ref_id"] for item in both}) == len(both) == 2
        assert re.fullmatch(r"[0-9a-f]{8}", passage["ref_id"])
        assert passage["ref_id"] in {item["ref_id"] for item in both}
        other = await call(search, "search_knowledge", query="报销", file_name="别的.pdf")
        assert other["error"]["code"] == "DOCUMENT_NOT_FOUND"
        spaced = await call(search, "search_knowledge", query="报销", file_name="手 册.PDF")
        assert spaced["data"]["passages"]
        documents = await call(search, "list_documents")
        assert [(d["file_name"], d["chunks"]) for d in documents["data"]["documents"]] == [
            ("手册.pdf", 2)
        ]

    asyncio.run(exercise())


def test_one_call_submits_every_file_and_status_shows_the_latest_job(tmp_path):
    for n in range(12):
        (tmp_path / f"{n:02}.pdf").write_bytes(b"pdf%d" % n)

    async def parse(path):
        return HANDBOOK

    async def exercise():
        pipeline = Pipeline(tmp_path, store=memory_store(), embedder=FakeEmbedder(), parse=parse)
        server = ingest_server.create_server(pipeline)
        for expected in ("已入库", "内容没有变化"):
            assert (await call(server, "ingest_documents"))["data"]["submitted"] == 12
            for job in pipeline.latest_jobs():
                await finish(pipeline, job)
            status = (await call(server, "get_ingest_status"))["data"]
            assert (status["total"], status["done"]) == (12, 12)
            assert all(item["message"].startswith(expected) for item in status["files"])

    asyncio.run(exercise())


def test_names_match_loosely_only_when_unambiguous():
    names = ["议题4+说明（草案）.pdf", "a b.pdf", "ab.pdf"]
    assert match_name("议题 4+说明(草案).pdf", names) == names[0]
    assert match_name("ab.pdf", names) == "ab.pdf"
    assert match_name("a  b.pdf", names) is None
    assert match_name("议题5.pdf", names) is None


def test_reingest_skips_same_content_and_replaces_changed_content(tmp_path):
    file = tmp_path / "手册.docx"
    file.write_bytes(b"v1")
    results = [HANDBOOK, structured(("休假", "年假十五天。")), structured(("休假", "年假二十天。"))]
    parsed = []

    async def parse(path):
        parsed.append(path)
        return results[len(parsed) - 1]

    async def exercise():
        store = memory_store()
        pipeline = Pipeline(tmp_path, store=store, embedder=FakeEmbedder(), parse=parse)

        async def texts():
            return sorted(h["text"] for h in await store.search([1, 1, 1, 1], limit=10))

        await finish(pipeline, pipeline.submit("手册.docx"))
        again = await finish(pipeline, pipeline.submit("手册.docx"))
        assert again.status == "done" and len(parsed) == 1

        file.write_bytes(b"v2")
        await finish(pipeline, pipeline.submit("手册.docx"))
        assert await texts() == ["年假十五天。"]
        await finish(pipeline, pipeline.submit("手册.docx", force=True))
        assert await texts() == ["年假二十天。"] and len(parsed) == 3

    asyncio.run(exercise())


def test_failures_keep_old_content_and_hide_internal_details(tmp_path):
    file = tmp_path / "手册.pdf"
    file.write_bytes(b"v1")
    outcomes = [
        HANDBOOK,
        ParseError("文档解析失败：文件已加密"),
        httpx.ConnectError("127.0.0.1 private detail"),
        RuntimeError("private detail"),
        {"pages": []},
    ]

    async def parse(path):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def exercise():
        store = memory_store()
        pipeline = Pipeline(tmp_path, store=store, embedder=FakeEmbedder(), parse=parse)
        await finish(pipeline, pipeline.submit("手册.pdf"))
        messages = []
        for version in range(4):
            file.write_bytes(f"broken {version}".encode())
            job = await finish(pipeline, pipeline.submit("手册.pdf"))
            assert job.status == "failed"
            messages.append(job.message)
        assert messages[0] == "文档解析失败：文件已加密"
        assert "private" not in "".join(messages)
        assert len(await store.search([1, 1, 1, 1], limit=10)) == 2

    asyncio.run(exercise())


def test_only_files_inside_the_documents_directory_are_accepted(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (tmp_path / "secret.pdf").write_bytes(b"secret")
    (docs / "link.pdf").symlink_to(tmp_path / "secret.pdf")
    (docs / "note.txt").write_bytes(b"txt")
    (docs / "empty.pdf").touch()

    async def exercise():
        pipeline = Pipeline(docs, store=memory_store(), embedder=FakeEmbedder())
        names = [
            "../secret.pdf",
            str(tmp_path / "secret.pdf"),
            "link.pdf",
            "note.txt",
            "empty.pdf",
            "无.pdf",
        ]
        for name in names:
            with pytest.raises(FileRejected):
                pipeline.submit(name)
        server = ingest_server.create_server(pipeline)
        rejected = await call(server, "ingest_documents", file_names=["../secret.pdf"])
        assert rejected["error"]["code"] == "FILE_REJECTED" and not pipeline.jobs

    asyncio.run(exercise())


def test_partial_write_is_not_treated_as_complete(tmp_path):
    async def exercise():
        store = memory_store()
        chunks = [Chunk("年假", 1, 1, ()), Chunk("报销", 1, 1, ())]
        await store.prepare(4)
        await store.replace("a.pdf", "v", chunks, [[1, 0, 0, 0], [0, 1, 0, 0]])
        assert await store.complete("a.pdf", "v") == 2
        [hit] = await store.search([0, 1, 0, 0], limit=1)
        points, _ = await store.client.scroll(store.name)
        await store.client.delete(
            store.name, [p.id for p in points if p.payload["text"] == hit["text"]]
        )
        assert await store.complete("a.pdf", "v") == 0
        with pytest.raises(ValueError, match="向量维度"):
            await store.prepare(8)

    asyncio.run(exercise())


def test_mineru_client_uploads_polls_and_reads_result(tmp_path, monkeypatch):
    monkeypatch.setattr("knowledge.mineru.POLL_SECONDS", 0)
    file = tmp_path / "手册.pdf"
    file.write_bytes(b"content")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("structured_content.json", json.dumps(HANDBOOK))
    base = config.MINERU_URL
    uploaded, polls = [], []
    failing = False

    def handler(request):
        path = request.url.path
        item = {"file_id": "f", "file_name": "手册.pdf"}
        if request.method == "POST":
            assert json.loads(request.content)["files"] == [{"file_name": "手册.pdf", "bytes": 7}]
            link = {"url": f"{base}/v1/tasks/t/uploads/f", "headers": {"X-Up": "1"}}
            return httpx.Response(
                202,
                json={
                    "task_id": "t",
                    "status": "waiting-file",
                    "files": [{**item, "status": "waiting-file", "upload": link}],
                },
            )
        if request.method == "PUT":
            assert request.headers["x-up"] == "1"
            uploaded.append(request.content)
            return httpx.Response(200, json={})
        if path.endswith("/content"):
            return httpx.Response(200, content=archive.getvalue())
        polls.append(path)
        if failing:
            error = {"code": "parse_failed", "message": "文件已加密"}
            return httpx.Response(
                200,
                json={
                    "task_id": "t",
                    "status": "failed",
                    "files": [{**item, "status": "failed", "error": error}],
                },
            )
        status = "running" if len(polls) == 1 else "completed"
        return httpx.Response(
            200,
            json={
                "task_id": "t",
                "status": status,
                "files": [{**item, "status": status, "result_url": f"{base}/v1/files/f/content"}],
            },
        )

    async def exercise():
        nonlocal failing
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert await parse_file(file, client=client) == HANDBOOK
            assert uploaded == [b"content"] and len(polls) == 2
            failing = True
            with pytest.raises(ParseError, match="文件已加密"):
                await parse_file(file, client=client)

    asyncio.run(exercise())


def test_embedder_batches_keep_order_and_mark_queries():
    requests = []

    def handler(request):
        batch = json.loads(request.content)["input"]
        requests.append(batch)
        rows = [{"index": i, "embedding": [float(len(t))]} for i, t in enumerate(batch)]
        return httpx.Response(200, json={"data": rows[::-1]})

    async def exercise():
        embedder = Embedder(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        texts = ["字" * n for n in range(1, BATCH + 4)]
        assert await embedder.documents(texts) == [[float(n)] for n in range(1, BATCH + 4)]
        assert [len(batch) for batch in requests] == [BATCH, 3]
        await embedder.query("年假几天")
        assert requests[-1][0].startswith("Instruct: ") and requests[-1][0].endswith(
            "Query:年假几天"
        )

    asyncio.run(exercise())


def test_search_failure_is_reported_as_retryable():
    class Broken(FakeEmbedder):
        async def query(self, text):
            raise httpx.ConnectError("private detail")

    result = asyncio.run(
        call(search_server.create_server(memory_store(), Broken()), "search_knowledge", query="x")
    )
    assert result["error"]["retryable"] is True and "private" not in str(result)


def test_service_addresses_must_be_local(monkeypatch):
    monkeypatch.setenv("QNA_MINERU_URL", "http://example.com:8002")
    with pytest.raises(ValueError, match="127.0.0.1"):
        config.local_url("QNA_MINERU_URL", "")


def test_html_pages_are_listed_without_saved_page_assets(tmp_path):
    (tmp_path / "通知_files").mkdir()
    for name in ("通知.html", "旧版.HTM", "通知_files/saved_resource.html", "通知_files/附件.pdf"):
        (tmp_path / name).write_bytes(b"x")
    pipeline = Pipeline(tmp_path, store=None, embedder=None)
    assert set(pipeline.files()) == {"通知.html", "旧版.HTM", "通知_files/附件.pdf"}
    assert pipeline.resolve("旧版.HTM").name == "旧版.HTM"


def test_undeclared_gbk_page_is_converted_and_others_are_untouched():
    page = "<html><body>借阅规定</body></html>"
    assert normalize_html(page.encode("gbk")) == page.encode()
    declared = page.replace("<body>", '<meta charset="gb2312"><body>').encode("gbk")
    for content in (page.encode(), declared, page.encode("utf-16"), b"\x81\xff\xff"):
        assert normalize_html(content) == content
