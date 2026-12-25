import os
import subprocess
import sys


def test_agent_disables_inherited_tracing_on_startup():
    # A fresh interpreter exercises the same import order as uvicorn agent.server:app.
    probe = """
import sys

connections = []
def record_connection(event, args):
    if event == 'socket.connect':
        connections.append(args[1])
        raise RuntimeError('unexpected network connection')
sys.addaudithook(record_connection)

from agent.server import app
from langchain_core.callbacks import CallbackManager
from langchain_core.language_models.fake_chat_models import FakeListChatModel
assert not any(type(h).__name__ == 'LangChainTracer' for h in CallbackManager.configure().handlers)
assert FakeListChatModel(responses=['ok']).invoke('test').content == 'ok'
assert not connections, connections
"""
    env = {
        **os.environ,
        "LANGSMITH_TRACING": "true",
        "LANGSMITH_TRACING_V2": "true",
        "LANGCHAIN_TRACING": "true",
        "LANGCHAIN_TRACING_V2": "true",
        "LANGCHAIN_HANDLER": "true",
        "LANGSMITH_API_KEY": "test-only",
        "LANGSMITH_ENDPOINT": "http://127.0.0.1:1",
    }
    subprocess.run([sys.executable, "-c", probe], env=env, check=True, timeout=30)
