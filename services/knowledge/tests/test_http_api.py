"""网页知识库管理面板的接口。"""

import asyncio

import httpx
import pytest
from knowledge import http_api, ingest_server
from knowledge.pipeline import Pipeline
from test_knowledge import HANDBOOK, FakeEmbedder, finish, memory_store


def run(docs, scenario):
    async def parse(path):
        return HANDBOOK

    async def exercise():
        pipeline = Pipeline(docs, store=memory_store(), embedder=FakeEmbedder(), parse=parse)
        transport = httpx.ASGITransport(
            app=ingest_server.create_server(pipeline).streamable_http_app()
        )
        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:8766/api/knowledge"
        ) as client:
            await scenario(client, pipeline)

    asyncio.run(exercise())


async def upload(client, name, content=b"pdf", **options):
    return await client.post("/upload", files={"file": (name, content)}, **options)


def message(response):
    return response.json()["error"]["message"]


def test_uploaded_file_is_saved_indexed_and_reported(tmp_path):
    docs = tmp_path / "docs"

    async def scenario(client, pipeline):
        assert (await client.get("/status")).json()["documents"] == []
        response = await upload(client, "员工 手册（新）.pdf")
        job = response.json()["job"]
        assert response.status_code == 202 and job["file_name"] == "员工 手册（新）.pdf"
        await finish(pipeline, pipeline.jobs[job["job_id"]])
        assert (await client.get(f"/jobs/{job['job_id']}")).json()["status"] == "done"
        status = (await client.get("/status")).json()
        assert (status["total_documents"], status["total_chunks"]) == (1, 2)
        assert status["source_files"] == [{"file_name": "员工 手册（新）.pdf", "indexed": True}]
        assert [path.name for path in docs.iterdir()] == ["员工 手册（新）.pdf"]
        assert (await client.get("/jobs/unknown")).status_code == 404

    run(docs, scenario)


def test_same_name_never_overwrites_the_existing_file(tmp_path):
    (tmp_path / "手册.pdf").write_bytes(b"original")

    async def scenario(client, pipeline):
        changed = await upload(client, "手册.pdf", b"changed")
        assert changed.status_code == 409 and "没有覆盖" in message(changed)
        assert (await upload(client, "手册.pdf", b"original")).status_code == 202
        await asyncio.gather(*pipeline.tasks.values())
        assert (tmp_path / "手册.pdf").read_bytes() == b"original"
        assert len(list(tmp_path.iterdir())) == 1

    run(tmp_path, scenario)


@pytest.mark.parametrize(
    ("name", "content", "status"),
    [
        ("说明.txt", b"x", 415),
        (".pdf", b"x", 400),
        ("~$手册.docx", b"x", 400),
        ("手\u202e册.pdf", b"x", 400),
        ("长" * 100 + ".pdf", b"x", 400),
        ("空.pdf", b"", 400),
        ("大.pdf", b"x" * 101, 413),
    ],
)
def test_rejected_uploads_leave_nothing_behind(tmp_path, monkeypatch, name, content, status):
    monkeypatch.setattr(http_api, "MAX_UPLOAD_BYTES", 100)

    async def scenario(client, pipeline):
        response = await upload(client, name, content)
        assert response.status_code == status and message(response)
        assert not list(tmp_path.iterdir()) and not pipeline.jobs

    run(tmp_path, scenario)


def test_path_in_file_name_cannot_leave_the_directory(tmp_path):
    docs = tmp_path / "docs"

    async def scenario(client, pipeline):
        for name in ("../../外面.pdf", "C:\\资料\\里面.pdf"):
            assert (await upload(client, name)).status_code == 202
        await asyncio.gather(*pipeline.tasks.values())

    run(docs, scenario)
    assert {path.name for path in docs.iterdir()} == {"外面.pdf", "里面.pdf"}
    assert [path.name for path in tmp_path.iterdir()] == ["docs"]


def test_oversized_and_malformed_requests_are_rejected_early(tmp_path):
    async def scenario(client, pipeline):
        too_long = {"content-length": str(http_api.MAX_UPLOAD_BYTES * 2)}
        assert (await client.post("/upload", content=b"x", headers=too_long)).status_code == 413
        form = {"content-type": "multipart/form-data"}
        assert (await client.post("/upload", content=b"x", headers=form)).status_code == 400
        assert (await client.post("/upload", data={"file": "文字"})).status_code == 400

    run(tmp_path, scenario)


def test_other_websites_cannot_use_the_api(tmp_path):
    async def scenario(client, pipeline):
        for headers in ({"sec-fetch-site": "cross-site"}, {"host": "evil.example"}):
            assert (await client.get("/status", headers=headers)).status_code == 403
            assert (await upload(client, "手册.pdf", headers=headers)).status_code == 403
        assert not list(tmp_path.iterdir())
        own = {"sec-fetch-site": "same-origin"}
        assert (await client.get("/status", headers=own)).status_code == 200

    run(tmp_path, scenario)


def test_store_failure_is_explained(tmp_path):
    async def scenario(client, pipeline):
        async def broken():
            raise ConnectionError

        pipeline.store.documents = broken
        response = await client.get("/status")
        assert response.status_code == 503 and "Qdrant" in message(response)

    run(tmp_path, scenario)
