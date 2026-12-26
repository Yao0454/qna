"""资料目录的增加、修改和删除会反映到知识库。"""

import asyncio
import os

import pytest
from knowledge import sync as sync_module
from knowledge.mineru import ParseError
from knowledge.pipeline import Pipeline
from knowledge.sync import DirectorySync
from test_knowledge import FakeEmbedder, memory_store, structured


@pytest.fixture
def docs(tmp_path):
    folder = tmp_path / "docs"
    folder.mkdir()
    return folder


def build(docs, store=None):
    parsed = []

    async def parse(path):
        content = path.read_text()
        parsed.append(content)
        if content == "坏文件":
            raise ParseError("解析失败")
        return structured(("正文", content))

    pipeline = Pipeline(docs, store=store or memory_store(), embedder=FakeEmbedder(), parse=parse)
    return DirectorySync(pipeline), parsed


async def scan(sync, times=1):
    for _ in range(times):
        await sync.scan()
        await asyncio.gather(*sync.pipeline.tasks.values())


async def names(sync):
    return [item["file_name"] for item in await sync.pipeline.store.documents()]


def test_add_change_and_delete_follow_the_directory(docs):
    async def exercise():
        sync, parsed = build(docs)
        file = docs / "手册.pdf"
        file.write_text("年假十天")
        await scan(sync)
        assert parsed == []
        file.write_text("年假十天，还没传完")
        await scan(sync)
        assert parsed == []
        await scan(sync, 3)
        assert parsed == ["年假十天，还没传完"] and await names(sync) == ["手册.pdf"]

        file.write_text("年假十五天")
        await scan(sync, 3)
        [hit] = await sync.pipeline.store.search(await FakeEmbedder().query("年假"), limit=5)
        assert hit["text"] == "年假十五天"

        # 内容没变，只有修改时间变了。
        os.utime(file, (1, 1))
        await scan(sync, 3)
        assert len(parsed) == 2

        file.unlink()
        await scan(sync)
        assert await names(sync) == ["手册.pdf"]
        await scan(sync)
        assert await names(sync) == [] and not sync.pipeline.latest_jobs()

    asyncio.run(exercise())


def test_restart_does_not_parse_again_and_missing_directory_deletes_nothing(docs):
    async def exercise():
        sync, parsed = build(docs)
        (docs / "手册.pdf").write_text("年假十天")
        await scan(sync, 2)
        restarted, parsed_again = build(docs, sync.pipeline.store)
        await scan(restarted, 3)
        assert len(parsed) == 1 and parsed_again == [] and not restarted.pipeline.jobs

        docs.rename(docs.with_name("moved"))
        await scan(restarted, 3)
        assert await names(restarted) == ["手册.pdf"]

    asyncio.run(exercise())


def test_failures_retry_a_limited_number_of_times(docs, monkeypatch):
    async def exercise():
        sync, parsed = build(docs)
        (docs / "坏.pdf").write_text("坏文件")
        (docs / "空.pdf").touch()
        (docs / "好.pdf").write_text("年假")
        await scan(sync, 6)
        assert parsed.count("坏文件") == 1 and await names(sync) == ["好.pdf"]

        monkeypatch.setattr(sync_module, "RETRY_SECONDS", (0, 0, 0))
        sync.submitted.clear()
        await scan(sync, 20)
        assert parsed.count("坏文件") == 1 + 1 + 3

        (docs / "坏.pdf").write_text("报销")
        await scan(sync, 3)
        assert await names(sync) == ["坏.pdf", "好.pdf"]

    asyncio.run(exercise())


def test_one_failed_scan_does_not_stop_the_loop(docs):
    async def exercise():
        sync, _ = build(docs)
        calls = []

        async def broken():
            calls.append(1)
            raise ConnectionError

        sync.scan = broken
        task = asyncio.create_task(sync.run(0))
        while len(calls) < 3:
            await asyncio.sleep(0)
        task.cancel()

    asyncio.run(exercise())
