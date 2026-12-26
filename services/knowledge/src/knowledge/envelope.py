"""把工具结果包成智能体能识别的信封，使结果可以作为引用展示。"""

from typing import Any
from uuid import uuid4


def success(tool: str, datasource: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "data": data,
        "source": {"ref_id": uuid4().hex[:8], "tool": tool, "datasource": datasource},
    }


def failure(code: str, message: str, *, retryable: bool = False) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "retryable": retryable}}
