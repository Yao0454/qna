"""两个 MCP 服务共用的日志设置。"""

import logging

from anyio import ClosedResourceError


def _keep(record: logging.LogRecord) -> bool:
    """客户端用完就断开时，MCP 库会按错误打印整段堆栈，实际没有问题，这里去掉。"""
    return not (record.exc_info and isinstance(record.exc_info[1], ClosedResourceError))


def setup_logging() -> None:
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("mcp.server.streamable_http").addFilter(_keep)
