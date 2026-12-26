"""读取知识库服务的配置，并校验依赖服务都在本机。"""

import os
from pathlib import Path
from urllib.parse import urlsplit


def local_url(name: str, default: str) -> str:
    """读取一个本机服务地址。文档内容会发往这些地址，所以只接受 127.0.0.1。"""
    value = os.environ.get(name) or default
    url = urlsplit(value)
    if url.scheme != "http" or url.hostname != "127.0.0.1" or url.username is not None:
        raise ValueError(f"{name} 须使用 http://127.0.0.1:<端口>")
    return value.rstrip("/")


QDRANT_URL = local_url("QNA_QDRANT_URL", "http://127.0.0.1:6333")
EMBED_URL = local_url("QNA_EMBED_BASE_URL", "http://127.0.0.1:8001/v1")
MINERU_URL = local_url("QNA_MINERU_URL", "http://127.0.0.1:8002")

EMBED_MODEL = os.environ.get("QNA_EMBED_MODEL") or "Qwen3-Embedding-0.6B"
COLLECTION = os.environ.get("QNA_COLLECTION") or "knowledge"
# *   待入库文件的目录。入库工具只能读取这个目录里的文件。
DOCS_DIR = Path(os.environ.get("QNA_DOCS_DIR") or "data/documents").expanduser()

# *   每隔多少秒让知识库跟随资料目录更新一次，0 表示关闭自动同步。
SYNC_SECONDS = float(os.environ.get("QNA_SYNC_SECONDS") or 10)

SEARCH_PORT = int(os.environ.get("QNA_SEARCH_PORT") or 8765)
INGEST_PORT = int(os.environ.get("QNA_INGEST_PORT") or 8766)
