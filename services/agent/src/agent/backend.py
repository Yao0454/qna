"""为 Agent 提供会话临时文件和只读项目文件。"""

from pathlib import Path

from deepagents import FilesystemPermission
from deepagents.backends import CompositeBackend, FilesystemBackend, StateBackend

PACKAGE_DIR = Path(__file__).resolve().parent
AGENT_DIR = PACKAGE_DIR if (PACKAGE_DIR / "prompt").is_dir() else PACKAGE_DIR.parents[1]
SKILL_DIR = AGENT_DIR / "skills"

backend = CompositeBackend(
    default=StateBackend(),
    routes={
        "/skills/": FilesystemBackend(root_dir=SKILL_DIR),
        "/memory/": FilesystemBackend(root_dir=AGENT_DIR / "memory"),
    },
)
deny_skill_access = FilesystemPermission(
    paths=["/skills/**"], operations=["read", "write"], mode="deny"
)
deny_memory_write = FilesystemPermission(paths=["/memory/**"], operations=["write"], mode="deny")
