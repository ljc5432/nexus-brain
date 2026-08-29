from __future__ import annotations

from dataclasses import dataclass

from langchain_core.runnables import RunnableConfig

RESEARCH_GRAPH_NAMESPACE = "research"
RESEARCH_GRAPH_RECURSION_DEPTH = 1


@dataclass(frozen=True, slots=True)
class ResearchCheckpointIdentity:
    run_id: str

    @property
    def thread_id(self) -> str:
        return f"{RESEARCH_GRAPH_NAMESPACE}:{self.run_id}"


def checkpoint_config(run_id: str) -> RunnableConfig:
    """Return the stable LangGraph thread identity for a durable research run."""

    identity = ResearchCheckpointIdentity(run_id=run_id)
    config: RunnableConfig = {"configurable": {"thread_id": identity.thread_id}}
    return config
