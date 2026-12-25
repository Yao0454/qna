import os

# Apply the project's local-only tracing policy before LangChain reads its environment.
os.environ.update(
    LANGSMITH_TRACING="false",
    LANGSMITH_TRACING_V2="false",
    LANGCHAIN_TRACING="false",
    LANGCHAIN_TRACING_V2="false",
    LANGCHAIN_HANDLER="false",
)


def main() -> None:
    import uvicorn

    uvicorn.run(
        "agent.server:app", host="127.0.0.1", port=int(os.getenv("QNA_AGENT_PORT", "28766"))
    )
